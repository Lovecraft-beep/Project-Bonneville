"""Tests for the UI-independent campaign application boundary."""

import json
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import campaign_world

import management
import tracks
from application import CampaignApplication
from brakes import BRAKE_CATALOG, available_brakes
from campaign_runs import CampaignTestExecution
from chassis import CHASSIS_CATALOG, available_chassis
from diagnostics import EngineeringReport, RunDiagnosis
from engines import AVAILABLE_ENGINES, PIONEER_SINGLE_CYLINDER, available_engines
from gearbox import TRANSMISSION_CATALOG, available_transmissions
from management import CampaignState, load_campaign, save_campaign
from reliability import GEAR_FAILURE, RunOutcome
from research import aerodynamics_effects
from simulation import SimulationResult, TelemetrySample
from vehicle_designer import build_vehicle_from_garage_entry


class CampaignApplicationTests(unittest.TestCase):
    def test_constructor_loads_existing_campaign_or_creates_fresh_campaign(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            existing = CampaignState()
            existing.turn_number = 7
            save_campaign(existing, save_path)

            loaded_app = CampaignApplication(save_path)
            self.assertEqual(loaded_app.campaign.campaign_id, existing.campaign_id)
            self.assertEqual(loaded_app.campaign.turn_number, 7)

            fresh_path = Path(directory) / "fresh-campaign.json"
            fresh_app = CampaignApplication(fresh_path)
            self.assertIsInstance(fresh_app.campaign, CampaignState)
            self.assertEqual(fresh_app.campaign.turn_number, 1)
            self.assertFalse(fresh_path.exists())

    def test_new_campaign_resets_state_and_removes_existing_save(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            existing = CampaignState()
            existing.turn_number = 7
            save_campaign(existing, save_path)
            app = CampaignApplication(save_path)

            fresh = app.new_campaign()

            self.assertIs(fresh, app.campaign)
            self.assertNotEqual(fresh.campaign_id, existing.campaign_id)
            self.assertEqual(fresh.turn_number, 1)
            self.assertFalse(save_path.exists())

    def test_save_persists_current_campaign(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            app.campaign.team.name = "Test Bonneville Team"

            app.save()

            persisted = load_campaign(save_path)
            self.assertEqual(persisted.campaign_id, app.campaign.campaign_id)
            self.assertEqual(persisted.team.name, "Test Bonneville Team")

    def test_advance_turn_advances_and_automatically_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            self.assertEqual(app.campaign.turn_number, 1)

            app.advance_turn()

            self.assertEqual(app.campaign.turn_number, 2)
            self.assertEqual(load_campaign(save_path).turn_number, 2)

    def test_advance_turn_returns_management_result_unchanged(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            completed_ids = ("engine_technology", "tyre_technology")

            with patch(
                "management.advance_turn", return_value=completed_ids
            ) as advance:
                result = app.advance_turn()

            advance.assert_called_once_with(app.campaign, days=None)
            self.assertIs(result, completed_ids)

    def test_summary_has_expected_fields_and_is_json_serialisable(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            app.campaign.world.headlines = ["Test headline"]
            app.campaign.world.reactions = ["Test reaction"]

            summary = app.summary()

            self.assertEqual(
                set(summary),
                {
                    "campaign_id",
                    "turn_number",
                    "current_year",
                    "current_day_of_year",
                    "current_season",
                    "current_era",
                    "team",
                    "world_record",
                    "nearest_rival",
                    "headlines",
                    "reactions",
                },
            )
            self.assertEqual(
                set(summary["team"]),
                {
                    "name",
                    "cash",
                    "reputation",
                    "engineers",
                    "mechanics",
                    "workshop_level",
                },
            )
            self.assertEqual(
                set(summary["world_record"]),
                {"speed_mph", "holder", "year"},
            )
            self.assertEqual(summary["headlines"], ["Test headline"])
            self.assertEqual(summary["reactions"], ["Test reaction"])
            json.dumps(summary)

    def test_fresh_garage_summary_is_empty_and_json_serialisable(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")

            summary = app.garage_summary()

            self.assertEqual(
                summary,
                {
                    "cash": app.campaign.team.cash,
                    "record_attempt_active": False,
                    "can_design_vehicle": True,
                    "under_construction": [],
                    "vehicles": [],
                },
            )
            json.dumps(summary)

    def test_garage_summary_includes_active_vehicle_and_construction(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            entry = management.GarageVehicle(
                "Test Car",
                "improvised_chassis",
                PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission",
                "Wooden block brakes",
                engine_tune_stage=1,
                tyre_grip_factor=0.8,
                wear=20,
                damage=10,
            )
            app.campaign.garage.vehicles.append(entry)
            pending = deepcopy(entry)
            pending.vehicle_name = "Next Car"
            app.campaign.vehicle_construction.append(
                management.VehicleConstruction(pending, 4, 4, 2)
            )
            vehicle = build_vehicle_from_garage_entry(entry)
            before = deepcopy(app.campaign)

            summary = app.garage_summary()

            self.assertEqual(
                summary["vehicles"],
                [
                    {
                        "vehicle_name": "Test Car",
                        "condition": "Damaged",
                        "wear": 20,
                        "damage": 10,
                        "engine_name": vehicle.engine.name,
                        "engine_power_hp": vehicle.engine.power_hp,
                        "gearbox_name": "2-Speed Transmission",
                        "brakes_name": "Wooden block brakes",
                        "mass_kg": vehicle.mass,
                        "tyre_grip_factor": vehicle.tyre_grip_factor,
                        "workshop_action": "",
                        "workshop_turns_total": 0,
                        "workshop_turns_remaining": 0,
                        "unavailable_reason": None,
                    }
                ],
            )
            self.assertNotEqual(vehicle.engine.power_hp, PIONEER_SINGLE_CYLINDER.power_hp)
            self.assertLess(vehicle.tyre_grip_factor, 0.8)
            self.assertEqual(
                summary["under_construction"],
                [
                    {
                        "vehicle_name": "Next Car",
                        "complexity": 4,
                        "turns_total": 4,
                        "turns_completed": 2,
                        "turns_remaining": 2,
                    }
                ],
            )
            json.dumps(summary)
            self.assertEqual(app.campaign, before)

    def test_garage_summary_uses_existing_unavailability_and_attempt_rules(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            for name, damage, action, remaining in (
                ("Heavy", 60, "", 0),
                ("Destroyed", 100, "", 0),
                ("In workshop", 60, "Major repair", 2),
            ):
                entry = management.GarageVehicle(
                    name,
                    "improvised_chassis",
                    PIONEER_SINGLE_CYLINDER.name,
                    "2-Speed Transmission",
                    "Wooden block brakes",
                    damage=damage,
                    workshop_action=action,
                    workshop_turns_total=remaining,
                    workshop_turns_remaining=remaining,
                )
                app.campaign.garage.vehicles.append(entry)
            app.campaign.record_attempt = management.CampaignRecordAttempt(
                "team_record", "Heavy", "Public Roads", 1924, 2
            )
            before = deepcopy(app.campaign)

            summary = app.garage_summary()

            self.assertTrue(summary["record_attempt_active"])
            self.assertFalse(summary["can_design_vehicle"])
            self.assertEqual(
                [item["unavailable_reason"] for item in summary["vehicles"]],
                [
                    management.vehicle_unavailable_reason(entry)
                    for entry in app.campaign.garage.vehicles
                ],
            )
            self.assertTrue(all(item["unavailable_reason"] for item in summary["vehicles"]))
            self.assertEqual(summary["vehicles"][2]["workshop_action"], "Major repair")
            self.assertEqual(summary["vehicles"][2]["workshop_turns_total"], 2)
            self.assertEqual(summary["vehicles"][2]["workshop_turns_remaining"], 2)
            json.dumps(summary)
            self.assertEqual(app.campaign, before)

    def test_vehicle_test_summary_rebuilds_vehicle_and_preserves_campaign(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            entry = management.GarageVehicle(
                "Test Car",
                "improvised_chassis",
                PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission",
                "Wooden block brakes",
                engine_tune_stage=1,
                tyre_grip_factor=0.8,
                wear=20,
                damage=10,
                aerodynamics_technology=("wind_deflector",),
            )
            app.campaign.garage.vehicles.append(entry)
            app.campaign.tests_this_session = 2
            app.campaign.record_runs_this_session = 1
            app.campaign.venues_paid_this_session = ["Public Roads"]
            app.campaign.record_attempt = management.CampaignRecordAttempt(
                "team_record", "Test Car", "Public Roads", 1924, 2
            )
            vehicle = build_vehicle_from_garage_entry(entry)
            if vehicle.brakes is None:
                self.fail("rebuilt vehicle should have brakes")
            before = deepcopy(app.campaign)

            with patch.object(app, "save") as save:
                summary = app.vehicle_test_summary("Test Car")

            self.assertEqual(
                {key: summary[key] for key in (
                    "vehicle_name", "condition", "wear", "damage", "engine_name",
                    "engine_power_hp", "gearbox_name", "brakes_name", "mass_kg",
                    "drag_coefficient", "frontal_area_m2", "tyre_grip_factor",
                    "unavailable_reason",
                )},
                {
                    "vehicle_name": vehicle.name,
                    "condition": entry.condition,
                    "wear": entry.wear,
                    "damage": entry.damage,
                    "engine_name": vehicle.engine.name,
                    "engine_power_hp": vehicle.engine.power_hp,
                    "gearbox_name": vehicle.gearbox.name,
                    "brakes_name": vehicle.brakes.name,
                    "mass_kg": vehicle.mass,
                    "drag_coefficient": vehicle.cd,
                    "frontal_area_m2": vehicle.area,
                    "tyre_grip_factor": vehicle.tyre_grip_factor,
                    "unavailable_reason": management.vehicle_unavailable_reason(entry),
                },
            )
            self.assertEqual(summary["tests_this_session"], app.campaign.tests_this_session)
            self.assertEqual(
                summary["tests_remaining"], management.session_runs_remaining(app.campaign)
            )
            self.assertEqual(
                summary["venues"],
                [
                    {
                        "track_id": track_id,
                        "name": track.name,
                        "length_miles": track.length_miles,
                        "friction_factor": track.friction_factor,
                        "estimated_cost_gbp": management.calculate_session_run_cost(
                            app.campaign, track
                        ),
                    }
                    for track_id, track in tracks.available_tracks(
                        app.campaign.current_year
                    ).items()
                ],
            )
            self.assertEqual(
                next(venue["estimated_cost_gbp"] for venue in summary["venues"]
                     if venue["name"] == "Public Roads"),
                0,
            )
            json.dumps(summary, allow_nan=False)
            self.assertEqual(app.campaign, before)
            save.assert_not_called()
            self.assertFalse(save_path.exists())

    def test_vehicle_test_summary_uses_track_availability_for_campaign_year(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            app.campaign.garage.vehicles.append(
                management.GarageVehicle(
                    "Test Car", "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                    "2-Speed Transmission", "Wooden block brakes",
                )
            )
            fresh = app.vehicle_test_summary("Test Car")
            self.assertIsNone(fresh["unavailable_reason"])
            self.assertEqual(fresh["tests_this_session"], 0)
            self.assertEqual(
                fresh["tests_remaining"], management.session_runs_remaining(app.campaign)
            )
            json.dumps(fresh, allow_nan=False)
            for year in (1895, 1907, 1935, 1970):
                with self.subTest(year=year):
                    app.campaign.current_year = year
                    venues = app.vehicle_test_summary("Test Car")["venues"]
                    self.assertEqual(
                        {venue["track_id"] for venue in venues},
                        set(tracks.available_tracks(year)),
                    )

    def test_vehicle_test_summary_reports_unavailability(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            for name, damage, action, remaining in (
                ("Heavy", 60, "", 0),
                ("Destroyed", 100, "", 0),
                ("In workshop", 60, "Major repair", 2),
            ):
                entry = management.GarageVehicle(
                    name, "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                    "2-Speed Transmission", "Wooden block brakes",
                    damage=damage, workshop_action=action,
                    workshop_turns_total=remaining,
                    workshop_turns_remaining=remaining,
                )
                app.campaign.garage.vehicles.append(entry)
                with self.subTest(name=name):
                    reason = app.vehicle_test_summary(name)["unavailable_reason"]
                    self.assertTrue(reason)
                    self.assertEqual(reason, management.vehicle_unavailable_reason(entry))

    def test_vehicle_test_summary_rejects_non_active_vehicles(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            museum = management.GarageVehicle(
                "Museum car", "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission", "Wooden block brakes",
            )
            pending = deepcopy(museum)
            pending.vehicle_name = "Pending car"
            app.campaign.garage.museum.append(museum)
            app.campaign.vehicle_construction.append(
                management.VehicleConstruction(pending, 4, 4, 2)
            )
            before = deepcopy(app.campaign)
            for name in ("Unknown", "Museum car", "Pending car"):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    app.vehicle_test_summary(name)
            self.assertEqual(app.campaign, before)

    def test_fresh_vehicle_builder_summary_is_json_serialisable(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")

            summary = app.vehicle_builder_summary()

            self.assertTrue(summary["can_design_vehicle"])
            self.assertEqual(summary["suggested_name"], management.next_vehicle_name(app.campaign))
            self.assertEqual(summary["cash"], app.campaign.team.cash)
            self.assertEqual(summary["current_year"], app.campaign.current_year)
            self.assertEqual(summary["aerodynamics"]["researched_technology_ids"], [])
            json.dumps(summary, allow_nan=False)

    def test_vehicle_builder_summary_uses_campaign_choices_and_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            campaign = app.campaign
            campaign.research.chassis_technology.append("carriage_frame")
            campaign.research.engine_technology.append("wind_deflector")
            campaign.research.brake_technology.append("mechanical_drum_brakes")
            campaign.research.aerodynamics_technology.extend(
                ["wind_deflector", "wheel_fairings_spats"]
            )
            campaign.garage.vehicles.append(
                management.GarageVehicle(
                    "Test Car 01", "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                    "2-Speed Transmission", "Wooden block brakes",
                )
            )
            campaign.record_attempt = management.CampaignRecordAttempt(
                "team_record", "Test Car 01", "Public Roads", 1924, 2
            )
            before = deepcopy(campaign)

            summary = app.vehicle_builder_summary()

            self.assertFalse(summary["can_design_vehicle"])
            self.assertEqual(summary["suggested_name"], management.next_vehicle_name(campaign))
            self.assertEqual(
                summary["aerodynamics"],
                {
                    "researched_technology_ids": campaign.research.aerodynamics_technology,
                    "drag_reduction": aerodynamics_effects(
                        campaign.research.aerodynamics_technology
                    )["drag_reduction"],
                },
            )
            self.assertEqual(
                summary["chassis"],
                [
                    {
                        "chassis_id": item.chassis_id,
                        "name": item.name,
                        "mass_kg": item.mass_kg,
                        "cost_gbp": item.cost_gbp,
                        "description": item.description,
                        "drag_coefficient": item.drag_coefficient,
                        "frontal_area_m2": item.frontal_area_m2,
                        "tyre_grip_factor": item.tyre_grip_factor,
                    }
                    for item in available_chassis(campaign.research.chassis_technology)
                ],
            )
            self.assertEqual(
                summary["engines"],
                [
                    {
                        "name": item.name,
                        "power_hp": item.power_hp,
                        "purchase_cost_gbp": item.purchase_cost_gbp,
                        "reliability": item.reliability,
                    }
                    for item in available_engines(campaign.research.engine_technology)
                ],
            )
            self.assertEqual(
                summary["brakes"],
                [
                    {
                        "name": item.name,
                        "max_braking_g": item.max_braking_g,
                        "cost_gbp": item.cost_gbp,
                    }
                    for item in available_brakes(
                        campaign.current_year, campaign.research.brake_technology
                    )
                ],
            )
            self.assertGreater(summary["aerodynamics"]["drag_reduction"], 0)
            json.dumps(summary, allow_nan=False)
            summary["aerodynamics"]["researched_technology_ids"].clear()
            self.assertEqual(campaign, before)

    def test_available_gearboxes_use_stock_engine_and_research(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            app.campaign.research.gearbox_technology.append(
                "three_speed_sliding_mesh_gearbox"
            )
            app.campaign.engine_tune_stages[PIONEER_SINGLE_CYLINDER.name] = 3
            before = deepcopy(app.campaign)
            engine = AVAILABLE_ENGINES[PIONEER_SINGLE_CYLINDER.name]

            with patch(
                "application.available_transmissions", wraps=available_transmissions
            ) as get_transmissions:
                gearboxes = app.available_gearboxes_for_engine(engine.name)

            get_transmissions.assert_called_once_with(
                engine, app.campaign.research.gearbox_technology
            )
            self.assertEqual(
                gearboxes,
                [
                    {
                        "name": item.name,
                        "gear_count": item.gear_count,
                        "efficiency": item.efficiency,
                        "cost_gbp": item.cost_gbp,
                        "max_power_hp": item.max_power_hp,
                    }
                    for item in available_transmissions(
                        engine, app.campaign.research.gearbox_technology
                    )
                ],
            )
            self.assertEqual(len(gearboxes), 2)
            json.dumps(gearboxes, allow_nan=False)
            self.assertEqual(app.campaign, before)

    def test_available_gearboxes_handle_unlimited_rating_and_unknown_engine(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            engine = next(
                item for item in AVAILABLE_ENGINES.values()
                if item.torque_curve_type == "rocket"
            )
            before = deepcopy(app.campaign)

            gearboxes = app.available_gearboxes_for_engine(engine.name)

            self.assertEqual(
                [item["name"] for item in gearboxes],
                [
                    item.name for item in available_transmissions(
                        engine, app.campaign.research.gearbox_technology
                    )
                ],
            )
            self.assertEqual(gearboxes[0]["max_power_hp"], None)
            json.dumps(gearboxes, allow_nan=False)
            with self.assertRaisesRegex(ValueError, "unknown engine"):
                app.available_gearboxes_for_engine("unknown engine")
            self.assertEqual(app.campaign, before)

    def test_fresh_vehicle_build_quote_is_json_serialisable(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            before = deepcopy(app.campaign)

            quote = app.vehicle_build_quote(
                "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission", "Wooden block brakes",
            )

            self.assertEqual(quote["vehicle_name"], management.next_vehicle_name(app.campaign))
            self.assertEqual(quote["aerodynamics_technology"], [])
            json.dumps(quote, allow_nan=False)
            self.assertEqual(app.campaign, before)

    def test_vehicle_build_quote_uses_stock_components_and_preserves_state(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            campaign = app.campaign
            chassis = available_chassis(campaign.research.chassis_technology)[0]
            engine = available_engines(campaign.research.engine_technology)[0]
            gearbox = available_transmissions(engine, campaign.research.gearbox_technology)[0]
            brakes = available_brakes(campaign.current_year, campaign.research.brake_technology)[0]
            campaign.research.aerodynamics_technology.extend(
                ["wind_deflector", "basic_streamlining"]
            )
            campaign.engine_tune_stages[engine.name] = 3
            campaign.team.cash = 1
            campaign.garage.vehicles.append(
                management.GarageVehicle(
                    "Test Car 01", chassis.chassis_id, engine.name, gearbox.name,
                    brakes.name, gearbox_ratios=(7.0,), gearbox_final_drive=8.0,
                    engine_tune_stage=3,
                )
            )
            before = deepcopy(campaign)
            catalogues_before = deepcopy((CHASSIS_CATALOG, AVAILABLE_ENGINES, TRANSMISSION_CATALOG, BRAKE_CATALOG))

            with patch(
                "application.build_vehicle_from_garage_entry",
                wraps=build_vehicle_from_garage_entry,
            ) as build, patch.object(app, "save") as save:
                quote = app.vehicle_build_quote(
                    chassis.chassis_id, engine.name, gearbox.name, brakes.name
                )

            save.assert_not_called()
            entry = build.call_args.args[0]
            self.assertEqual(entry.engine_tune_stage, 0)
            self.assertEqual(entry.gearbox_ratios, ())
            self.assertIsNone(entry.gearbox_final_drive)
            vehicle = build_vehicle_from_garage_entry(entry)
            cost = round(chassis.cost_gbp + engine.purchase_cost_gbp + gearbox.cost_gbp + brakes.cost_gbp)
            complexity = management.vehicle_construction_complexity(entry)
            self.assertEqual(
                quote,
                {
                    "vehicle_name": management.next_vehicle_name(campaign),
                    "chassis_id": chassis.chassis_id,
                    "chassis_name": chassis.name,
                    "engine_name": engine.name,
                    "engine_power_hp": engine.power_hp,
                    "gearbox_name": gearbox.name,
                    "brakes_name": brakes.name,
                    "aerodynamics_technology": campaign.research.aerodynamics_technology,
                    "drag_reduction": aerodynamics_effects(
                        campaign.research.aerodynamics_technology
                    )["drag_reduction"],
                    "mass_kg": vehicle.mass,
                    "drag_coefficient": vehicle.cd,
                    "frontal_area_m2": vehicle.area,
                    "tyre_grip_factor": vehicle.tyre_grip_factor,
                    "total_cost_gbp": cost,
                    "complexity": complexity,
                    "build_turns": complexity,
                    "current_cash": 1,
                    "remaining_cash": 1 - cost,
                },
            )
            self.assertGreater(quote["drag_reduction"], 0)
            self.assertLess(quote["drag_coefficient"], chassis.drag_coefficient)
            self.assertLess(quote["remaining_cash"], 0)
            json.dumps(quote, allow_nan=False)
            quote["aerodynamics_technology"].clear()
            self.assertEqual(campaign, before)
            self.assertEqual(
                (CHASSIS_CATALOG, AVAILABLE_ENGINES, TRANSMISSION_CATALOG, BRAKE_CATALOG),
                catalogues_before,
            )
            self.assertFalse(save_path.exists())

    def test_vehicle_build_quote_validates_names_and_record_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            args = ("improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                    "2-Speed Transmission", "Wooden block brakes")
            for name, location in (
                ("Garage car", "garage"),
                ("Museum car", "museum"),
                ("Building car", "construction"),
            ):
                entry = management.GarageVehicle(name, *args)
                if location == "construction":
                    app.campaign.vehicle_construction.append(
                        management.VehicleConstruction(entry, 1, 1, 1)
                    )
                else:
                    getattr(app.campaign.garage, "vehicles" if location == "garage" else "museum").append(entry)

            before = deepcopy(app.campaign)
            quote = app.vehicle_build_quote(*args, vehicle_name="  New car  ")
            self.assertEqual(quote["vehicle_name"], "New car")
            for name in ("", "  ", " garage CAR ", " MUSEUM car ", " building CAR "):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    app.vehicle_build_quote(*args, vehicle_name=name)
            self.assertEqual(app.campaign, before)

            app.campaign.record_attempt = management.CampaignRecordAttempt(
                "team_record", "Garage car", "Public Roads", 1924, 2
            )
            before = deepcopy(app.campaign)
            with self.assertRaisesRegex(ValueError, "record attempt"):
                app.vehicle_build_quote(*args)
            self.assertEqual(app.campaign, before)

    def test_vehicle_build_quote_rejects_unknown_and_unavailable_components(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            campaign = app.campaign
            engine = PIONEER_SINGLE_CYLINDER
            args = ["improvised_chassis", engine.name,
                    "2-Speed Transmission", "Wooden block brakes"]
            locked = [
                next(item.chassis_id for item in CHASSIS_CATALOG
                     if item not in available_chassis(campaign.research.chassis_technology)),
                next(item.name for item in AVAILABLE_ENGINES.values()
                     if item not in available_engines(campaign.research.engine_technology)),
                next(item.name for item in TRANSMISSION_CATALOG
                     if item.required_technology is not None
                     and item not in available_transmissions(engine, campaign.research.gearbox_technology)),
                next(item.name for item in BRAKE_CATALOG
                     if item not in available_brakes(campaign.current_year, campaign.research.brake_technology)),
            ]
            before = deepcopy(campaign)
            for index in range(4):
                for value in ("unknown", locked[index]):
                    choices = list(args)
                    choices[index] = value
                    with self.subTest(component=index, value=value), self.assertRaises(ValueError):
                        app.vehicle_build_quote(*choices)
            with self.assertRaises(ValueError):
                app.vehicle_build_quote(args[0], args[1], TRANSMISSION_CATALOG[0].name, args[3])
            self.assertEqual(campaign, before)

    def test_build_vehicle_queues_stock_vehicle_and_persists(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            campaign = app.campaign
            args = (
                "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission", "Wooden block brakes", "  New car  ",
            )
            campaign.research.aerodynamics_technology.extend(
                ["wind_deflector", "basic_streamlining"]
            )
            campaign.engine_tune_stages[PIONEER_SINGLE_CYLINDER.name] = 3
            campaign.garage.vehicles.append(
                management.GarageVehicle(
                    "Donor", *args[:4], engine_tune_stage=3,
                    gearbox_ratios=(7.0,), gearbox_final_drive=8.0,
                )
            )
            quote = app.vehicle_build_quote(*args)
            cash_before = campaign.team.cash
            gearbox = available_transmissions(
                PIONEER_SINGLE_CYLINDER, campaign.research.gearbox_technology
            )[0]

            with patch.object(
                app, "vehicle_build_quote", wraps=app.vehicle_build_quote
            ) as get_quote, patch("management.reset_vehicle_log") as reset_log:
                project = app.build_vehicle(*args)

            get_quote.assert_called_once_with(*args)
            self.assertIsInstance(project, management.VehicleConstruction)
            self.assertIs(campaign.vehicle_construction[0], project)
            self.assertEqual(campaign.team.cash, round(cash_before - quote["total_cost_gbp"], 2))
            entry = project.vehicle
            self.assertEqual(
                (entry.vehicle_name, entry.chassis_id, entry.engine_name,
                 entry.gearbox_name, entry.brakes_name),
                ("New car", *args[:4]),
            )
            self.assertEqual(
                entry.aerodynamics_technology,
                ("wind_deflector", "basic_streamlining"),
            )
            self.assertEqual(entry.engine_tune_stage, 0)
            self.assertEqual(entry.gearbox_ratios, ())
            self.assertIsNone(entry.gearbox_final_drive)
            vehicle = reset_log.call_args.args[0]
            reset_log.assert_called_once()
            self.assertEqual(vehicle.engine.power_hp, PIONEER_SINGLE_CYLINDER.power_hp)
            self.assertEqual(vehicle.gearbox.gears, gearbox.gears)
            self.assertEqual(vehicle.gearbox.final_drive, gearbox.final_drive)
            self.assertEqual(project.complexity, management.vehicle_construction_complexity(entry))
            self.assertEqual(project.complexity, quote["complexity"])
            self.assertEqual(project.turns_total, project.complexity)
            self.assertEqual(project.turns_remaining, project.complexity)
            restored = load_campaign(save_path)
            self.assertEqual(restored.team.cash, campaign.team.cash)
            self.assertEqual(restored.vehicle_construction, [project])

    def test_build_vehicle_rejects_insufficient_funds_without_saving(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            app.campaign.team.cash = 0
            before = deepcopy(app.campaign)
            args = (
                "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission", "Wooden block brakes", "New car",
            )

            with patch("management.build_vehicle", wraps=management.build_vehicle) as build:
                with patch.object(app, "save") as save:
                    with self.assertRaisesRegex(ValueError, "insufficient funds"):
                        app.build_vehicle(*args)

            build.assert_called_once()
            save.assert_not_called()
            self.assertFalse(save_path.exists())
            self.assertEqual(app.campaign, before)

    def test_build_vehicle_rejects_invalid_choices_duplicate_and_record_attempt(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            args = (
                "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission", "Wooden block brakes", "New car",
            )
            app.campaign.garage.museum.append(management.GarageVehicle("Existing", *args[:4]))
            before = deepcopy(app.campaign)
            with patch("management.build_vehicle") as build, patch.object(app, "save") as save:
                for index in range(4):
                    choices = list(args)
                    choices[index] = "unknown"
                    with self.subTest(component=index), self.assertRaises(ValueError):
                        app.build_vehicle(*choices)
                locked_chassis = next(
                    item.chassis_id for item in CHASSIS_CATALOG
                    if item.required_technology is not None
                )
                with self.assertRaisesRegex(ValueError, "unavailable chassis"):
                    app.build_vehicle(locked_chassis, *args[1:])
                with self.assertRaisesRegex(ValueError, "already in use"):
                    app.build_vehicle(*args[:4], " existing ")
                app.campaign.record_attempt = management.CampaignRecordAttempt(
                    "team_record", "Existing", "Public Roads", 1924, 2
                )
                locked = deepcopy(app.campaign)
                with self.assertRaisesRegex(ValueError, "record attempt"):
                    app.build_vehicle(*args)
                self.assertEqual(app.campaign, locked)
                app.campaign.record_attempt = None
                build.assert_not_called()
                save.assert_not_called()
            self.assertEqual(app.campaign, before)
            self.assertFalse(save_path.exists())

    def test_build_vehicle_rolls_back_late_value_error(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            args = (
                "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
                "2-Speed Transmission", "Wooden block brakes", "New car",
            )
            existing = management.VehicleConstruction(
                management.GarageVehicle("Existing", *args[:4]), 1, 1, 1
            )
            app.campaign.vehicle_construction.append(existing)
            projects = app.campaign.vehicle_construction
            before = deepcopy(app.campaign)

            with patch("management.reset_vehicle_log", side_effect=ValueError("log error")):
                with patch.object(app, "save") as save:
                    with self.assertRaisesRegex(ValueError, "log error"):
                        app.build_vehicle(*args)

            save.assert_not_called()
            self.assertEqual(app.campaign, before)
            self.assertIs(app.campaign.vehicle_construction, projects)
            self.assertIs(projects[0], existing)
            self.assertFalse(save_path.exists())

    def test_research_summary_is_json_serialisable_and_has_all_branches(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")

            summary = app.research_summary()

            self.assertEqual(
                set(summary["branches"]),
                {"Engine", "Chassis", "Aerodynamics", "Gearbox", "Tyres", "Brakes"},
            )
            self.assertEqual(
                set(summary),
                {
                    "current_era",
                    "available_engineers",
                    "total_engineers",
                    "cash",
                    "selected_development_program",
                    "development_programs",
                    "active_engineering_projects",
                    "branches",
                },
            )
            for branch in summary["branches"].values():
                self.assertTrue(branch["technologies"])
                for technology in branch["technologies"]:
                    self.assertEqual(
                        set(technology),
                        {
                            "technology_id",
                            "name",
                            "era",
                            "description",
                            "status",
                            "effective_project_cost",
                            "effective_project_turns",
                            "engineers_required",
                        },
                    )
            json.dumps(summary)

    def test_opening_research_statuses_follow_existing_prerequisites(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")

            summary = app.research_summary()

            self.assertEqual(summary["selected_development_program"], None)
            self.assertEqual(
                summary["branches"]["Aerodynamics"]["technologies"][0]["status"],
                "PROGRAM REQUIRED",
            )
            management.select_development_program(
                app.campaign, "aerodynamic_pioneer"
            )
            available_summary = app.research_summary()
            self.assertEqual(
                available_summary["branches"]["Aerodynamics"]["technologies"][0][
                    "status"
                ],
                "AVAILABLE",
            )
            for branch_name in (
                "Engine",
                "Chassis",
                "Gearbox",
                "Tyres",
                "Brakes",
            ):
                self.assertEqual(
                    available_summary["branches"][branch_name]["technologies"][0][
                        "status"
                    ],
                    "LOCKED",
                    branch_name,
                )

    def test_research_summary_tracks_project_and_completion_status(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            management.select_development_program(
                app.campaign, "aerodynamic_pioneer"
            )
            project = management.start_engineering_project(
                app.campaign, "aerodynamics", "wind_deflector"
            )

            summary = app.research_summary()

            self.assertEqual(
                summary["branches"]["Aerodynamics"]["technologies"][0]["status"],
                "IN PROGRESS",
            )
            self.assertEqual(
                summary["active_engineering_projects"][0]["technology_id"],
                "wind_deflector",
            )
            for _ in range(project.turns_remaining):
                management.advance_turn(app.campaign)

            completed_summary = app.research_summary()

            self.assertEqual(
                completed_summary["branches"]["Aerodynamics"]["technologies"][0][
                    "status"
                ],
                "COMPLETE",
            )
            self.assertEqual(completed_summary["active_engineering_projects"], [])

    def test_research_summary_does_not_mutate_campaign_state(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")
            before = deepcopy(app.campaign)

            app.research_summary()

            self.assertEqual(app.campaign, before)

    def test_application_can_be_used_without_importing_ui_modules(self):
        script = """
import sys
import tempfile
from pathlib import Path

from application import CampaignApplication
from engines import PIONEER_SINGLE_CYLINDER
from management import GarageVehicle

with tempfile.TemporaryDirectory() as directory:
    app = CampaignApplication(Path(directory) / "campaign.json")
    app.summary()
    app.garage_summary()
    app.campaign.garage.vehicles.append(GarageVehicle(
        "Test Car", "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
        "2-Speed Transmission", "Wooden block brakes",
    ))
    app.vehicle_test_summary("Test Car")
    app.vehicle_builder_summary()
    app.available_gearboxes_for_engine(PIONEER_SINGLE_CYLINDER.name)
    app.vehicle_build_quote(
        "improvised_chassis", PIONEER_SINGLE_CYLINDER.name,
        "2-Speed Transmission", "Wooden block brakes",
    )

assert "tkinter" not in sys.modules
assert "ui.app" not in sys.modules
assert "flask" not in sys.modules
"""
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
            check=False,
        )

        self.assertEqual(result.returncode, 0, result.stderr)

    def test_research_summary_exposes_development_program_choices(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")

            summary = app.research_summary()

            self.assertEqual(len(summary["development_programs"]), 3)
            self.assertEqual(
                {item["program_id"] for item in summary["development_programs"]},
                {
                    "aerodynamic_pioneer",
                    "power_gambler",
                    "engineering_perfectionist",
                },
            )
            json.dumps(summary)

    def test_select_development_program_persists_selection(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)
            era = app.campaign.current_era

            app.select_development_program("aerodynamic_pioneer")

            self.assertEqual(
                app.campaign.development_programs[era],
                "aerodynamic_pioneer",
            )

            restored = CampaignApplication(save_path)
            self.assertEqual(
                restored.campaign.development_programs[era],
                "aerodynamic_pioneer",
            )

    def test_select_development_program_rejects_invalid_choice(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)

            with self.assertRaises(ValueError):
                app.select_development_program("not_a_real_program")

            self.assertFalse(save_path.exists())
            self.assertEqual(app.campaign.development_programs, {})

    def test_start_research_project_persists_project(self):
        with tempfile.TemporaryDirectory() as directory:
            save_path = Path(directory) / "campaign.json"
            app = CampaignApplication(save_path)

            app.select_development_program("aerodynamic_pioneer")

            summary = app.research_summary()
            aero = summary["branches"]["Aerodynamics"]
            available = next(
                technology
                for technology in aero["technologies"]
                if technology["status"] == "AVAILABLE"
            )

            project = app.start_research_project(
                "aerodynamics",
                available["technology_id"],
            )

            self.assertEqual(project.technology_id, available["technology_id"])
            self.assertTrue(save_path.exists())

            restored = CampaignApplication(save_path)
            self.assertEqual(
                restored.campaign.engineering_projects[0].technology_id,
                available["technology_id"],
            )

class CampaignApplicationRunTestTests(unittest.TestCase):
    """Application-boundary tests for run_test; the simulation is mocked."""

    def make_app(self, directory):
        save_path = Path(directory) / "campaign.json"
        app = CampaignApplication(save_path)
        entry = management.GarageVehicle(
            "Test Car",
            "improvised_chassis",
            PIONEER_SINGLE_CYLINDER.name,
            "2-Speed Transmission",
            "Wooden block brakes",
        )
        app.campaign.garage.vehicles.append(entry)
        return app, entry, save_path

    def make_execution(self, entry, track, failed=False):
        diagnosis = RunDiagnosis(
            "Peak speed is traction limited.",
            "Telemetry shows sustained wheelspin.",
            "tyres",
            "tyre",
        )
        report = EngineeringReport(
            vehicle_name=entry.vehicle_name,
            track_name=track.name,
            diagnosis=diagnosis,
            recommendations=(
                "Research tyre technology.",
                "Review tyre grip when selecting a chassis.",
                "Use a higher-grip venue for the next test.",
            ),
            research_branch="tyre",
            run_status="ABORTED" if failed else "COMPLETED",
            completed=not failed,
            measured_mile_speed_mph=101.5,
            comparison="No comparable completed run at this venue yet.",
            target_assessment="All historical campaign targets have been completed.",
        )
        result = SimulationResult(
            track_miles=track.length_miles,
            measured_mile_time_seconds=35.5,
            measured_mile_speed_mph=101.5,
            peak_speed_mph=118.2,
            total_time_seconds=240.5,
            total_distance_miles=track.length_miles,
            average_acceleration_g=0.12,
            average_deceleration_g=0.31,
            full_throttle_seconds=180.0,
            gear_change_count=1,
            wheelspin_event_count=1,
            maximum_brake_temperature_c=250.0,
            completed=not failed,
            telemetry=[
                TelemetrySample(
                    time_seconds=10.0,
                    distance_miles=1.0,
                    speed_mph=50.0,
                    engine_rpm=2000,
                    acceleration_g=0.12,
                    wheelspin=True,
                    gear=1,
                    shifting=False,
                    brake_temperature_c=100.0,
                    brake_fade=False,
                    phase="acceleration",
                )
            ],
        )
        outcome = RunOutcome(
            failed=failed,
            repaired=False,
            failure_probability=0.4 if failed else 0.07,
            failure_type=GEAR_FAILURE if failed else None,
        )
        return CampaignTestExecution(
            vehicle=build_vehicle_from_garage_entry(entry),
            track=track,
            simulation_result=result,
            outcome=outcome,
            report=report,
            charged_cost_gbp=200.0,
            condition_note="Condition: Pristine / wear 0.3% / damage 0.0%",
            run_note=(
                "ABORTED: Gear failure. Failure probability 40.0%."
                if failed
                else "Completed. Measured mile 101.5 mph; peak 118.2 mph."
            ),
            garage_return_required=failed,
        )

    def test_run_test_resolves_vehicle_and_track_and_returns_exact_shape(self):
        with tempfile.TemporaryDirectory() as directory:
            app, entry, _ = self.make_app(directory)
            track = tracks.available_tracks(app.campaign.current_year)["7"]
            execution = self.make_execution(entry, track)
            with patch(
                "application.execute_campaign_test", return_value=execution
            ) as execute:
                result = app.run_test("Test Car", "7")

            execute.assert_called_once()
            self.assertIs(execute.call_args.args[0], app.campaign)
            self.assertIs(execute.call_args.args[1], entry)
            self.assertIs(execute.call_args.args[2], track)
            self.assertEqual(
                result,
                {
                    "vehicle_name": "Test Car",
                    "track_name": track.name,
                    "charged_cost_gbp": 200.0,
                    "run": {
                        "status": "COMPLETED",
                        "completed": True,
                        "measured_mile_speed_mph": 101.5,
                        "peak_speed_mph": 118.2,
                        "total_time_seconds": 240.5,
                        "average_acceleration_g": 0.12,
                        "average_deceleration_g": 0.31,
                    },
                    "outcome": {
                        "failed": False,
                        "repaired": False,
                        "failure_probability": 0.07,
                        "failure_name": None,
                    },
                    "condition": {
                        "condition": entry.condition,
                        "wear": entry.wear,
                        "damage": entry.damage,
                        "garage_return_required": False,
                    },
                    "debrief": {
                        "problem": "Peak speed is traction limited.",
                        "evidence": "Telemetry shows sustained wheelspin.",
                        "research_branch": "tyre",
                        "recommendations": [
                            "Research tyre technology.",
                            "Review tyre grip when selecting a chassis.",
                            "Use a higher-grip venue for the next test.",
                        ],
                        "comparison": "No comparable completed run at this venue yet.",
                        "target_assessment": (
                            "All historical campaign targets have been completed."
                        ),
                    },
                    "run_note": (
                        "Completed. Measured mile 101.5 mph; peak 118.2 mph."
                    ),
                },
            )
            json.dumps(result)

    def test_run_test_reports_failure_outcome_and_condition_after_the_run(self):
        with tempfile.TemporaryDirectory() as directory:
            app, entry, _ = self.make_app(directory)
            track = tracks.available_tracks(app.campaign.current_year)["7"]

            def fail_run(campaign, garage_entry, venue):
                garage_entry.wear = 0.3
                garage_entry.damage = 12.0
                return self.make_execution(garage_entry, venue, failed=True)

            with patch("application.execute_campaign_test", side_effect=fail_run):
                result = app.run_test("Test Car", "7")

            self.assertEqual(
                result["outcome"],
                {
                    "failed": True,
                    "repaired": False,
                    "failure_probability": 0.4,
                    "failure_name": "Gear failure",
                },
            )
            self.assertEqual(
                result["condition"],
                {
                    "condition": "Damaged",
                    "wear": 0.3,
                    "damage": 12.0,
                    "garage_return_required": True,
                },
            )
            self.assertEqual(result["run"]["status"], "ABORTED")
            self.assertFalse(result["run"]["completed"])
            json.dumps(result)

    def test_run_test_saves_after_success_and_state_survives_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            app, entry, save_path = self.make_app(directory)
            track = tracks.available_tracks(app.campaign.current_year)["7"]

            def mutate_and_succeed(campaign, garage_entry, venue):
                campaign.tests_this_session += 1
                campaign.completed_runs += 1
                campaign.venues_paid_this_session.append(venue.name)
                garage_entry.wear = 0.3
                return self.make_execution(garage_entry, venue)

            with patch(
                "application.execute_campaign_test",
                side_effect=mutate_and_succeed,
            ):
                app.run_test("Test Car", "7")

            self.assertTrue(save_path.exists())
            restored = CampaignApplication(save_path)
            self.assertEqual(restored.campaign.tests_this_session, 1)
            self.assertEqual(restored.campaign.completed_runs, 1)
            self.assertEqual(
                restored.campaign.venues_paid_this_session, [track.name]
            )
            self.assertEqual(restored.campaign.garage.vehicles[0].wear, 0.3)

    def test_run_test_rejects_unknown_vehicle_without_running_or_saving(self):
        with tempfile.TemporaryDirectory() as directory:
            app, _, save_path = self.make_app(directory)
            before = deepcopy(app.campaign)
            with patch("application.execute_campaign_test") as execute:
                with self.assertRaises(ValueError) as raised:
                    app.run_test("Ghost Car", "7")

            self.assertIn("unknown or inactive vehicle", str(raised.exception))
            execute.assert_not_called()
            self.assertFalse(save_path.exists())
            self.assertEqual(app.campaign, before)

    def test_run_test_rejects_unknown_or_unavailable_track(self):
        with tempfile.TemporaryDirectory() as directory:
            app, _, save_path = self.make_app(directory)
            # Track "1" (Bonneville Salt Flats) is not introduced until 1935.
            self.assertLess(app.campaign.current_year, 1935)
            for track_id in ("999", "1"):
                with self.subTest(track_id=track_id):
                    before = deepcopy(app.campaign)
                    with patch("application.execute_campaign_test") as execute:
                        with self.assertRaises(ValueError) as raised:
                            app.run_test("Test Car", track_id)

                    self.assertIn(
                        "unknown or unavailable track", str(raised.exception)
                    )
                    execute.assert_not_called()
                    self.assertFalse(save_path.exists())
                    self.assertEqual(app.campaign, before)

    def test_run_test_propagates_workflow_rejection_without_saving(self):
        with tempfile.TemporaryDirectory() as directory:
            app, entry, save_path = self.make_app(directory)
            before = deepcopy(app.campaign)
            with patch(
                "application.execute_campaign_test",
                side_effect=ValueError(
                    "this turn's test session is full; end the turn to start another"
                ),
            ) as execute:
                with self.assertRaises(ValueError) as raised:
                    app.run_test("Test Car", "7")

            self.assertIn("test session is full", str(raised.exception))
            execute.assert_called_once()
            self.assertFalse(save_path.exists())
            self.assertEqual(app.campaign, before)

    def test_summary_reports_nearest_rival_and_speed_gap(self):
        with tempfile.TemporaryDirectory() as directory:
            app = CampaignApplication(Path(directory) / "campaign.json")

            app.campaign.best_measured_mile_speed_mph = 100.0
            app.campaign.world.rivals = [
                campaign_world.RivalState(
                    "slow",
                    "Slower Rival",
                    "Test",
                    "Test",
                    1.0,
                    best_speed_mph=80.0,
                ),
                campaign_world.RivalState(
                    "near",
                    "Nearest Rival",
                    "Test",
                    "Test",
                    1.0,
                    best_speed_mph=104.0,
                ),
                campaign_world.RivalState(
                    "fast",
                    "Faster Rival",
                    "Test",
                    "Test",
                    1.0,
                    best_speed_mph=130.0,
                ),
            ]

            summary = app.summary()

            self.assertEqual(
                summary["nearest_rival"],
                {
                    "name": "Nearest Rival",
                    "speed_mph": 104.0,
                    "gap_mph": 4.0,
                },
            )
            json.dumps(summary)

if __name__ == "__main__":
    unittest.main()
