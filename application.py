"""UI-independent application boundary for campaign operations."""

from math import isfinite
from pathlib import Path

import management
import tracks
from brakes import available_brakes
from campaign_runs import execute_campaign_test
from chassis import available_chassis
from engines import AVAILABLE_ENGINES, available_engines
from gearbox import available_transmissions
from management import CampaignState, load_campaign, reset_campaign, save_campaign
from research import (
    AERODYNAMICS_TECHNOLOGY_TREE,
    BRAKE_TECHNOLOGY_TREE,
    CHASSIS_TECHNOLOGY_TREE,
    ENGINE_TECHNOLOGY_TREE,
    GEARBOX_TECHNOLOGY_TREE,
    TYRE_TECHNOLOGY_TREE,
    TECHNOLOGY_NAME_BY_ID,
    aerodynamics_effects,
)
from vehicle_designer import build_vehicle_from_garage_entry


class CampaignApplication:
    """Own the current campaign and expose application-level operations."""

    def __init__(self, save_path=management.CAMPAIGN_FILE):
        self.save_path = Path(save_path)
        self.campaign: CampaignState = load_campaign(self.save_path)

    def new_campaign(self):
        """Replace the current campaign with a fresh one."""
        self.campaign = reset_campaign(self.save_path)
        return self.campaign

    def load(self):
        """Load the campaign from the configured save path."""
        self.campaign = load_campaign(self.save_path)
        return self.campaign

    def save(self):
        """Persist the current campaign to the configured save path."""
        save_campaign(self.campaign, self.save_path)

    def advance_turn(self, days=None):
        """Advance and persist the campaign, returning completed research IDs."""
        completed = management.advance_turn(self.campaign, days=days)
        self.save()
        return completed

    def summary(self):
        """Return a JSON-serialisable snapshot of the campaign overview."""
        record = management.standing_world_record(self.campaign)
        if record is None:
            record_speed, record_holder, record_year = None, None, None
        else:
            record_speed, record_holder, record_year = record

        competing_rivals = [
            rival
            for rival in self.campaign.world.rivals
            if rival.best_speed_mph > 0
        ]
        nearest_rival = (
            min(
                competing_rivals,
                key=lambda rival: abs(
                    rival.best_speed_mph
                    - self.campaign.best_measured_mile_speed_mph
                ),
            )
            if competing_rivals
            else None
        )

        return {
            "campaign_id": self.campaign.campaign_id,
            "turn_number": self.campaign.turn_number,
            "current_year": self.campaign.current_year,
            "current_day_of_year": self.campaign.current_day_of_year,
            "current_season": self.campaign.current_season,
            "current_era": self.campaign.current_era,
            "team": {
                "name": self.campaign.team.name,
                "cash": self.campaign.team.cash,
                "reputation": self.campaign.team.reputation,
                "engineers": self.campaign.team.engineers,
                "mechanics": self.campaign.team.mechanics,
                "workshop_level": self.campaign.team.workshop_level,
            },
            "world_record": {
                "speed_mph": record_speed,
                "holder": record_holder,
                "year": record_year,
            },
            "nearest_rival": (
                {
                    "name": nearest_rival.name,
                    "speed_mph": nearest_rival.best_speed_mph,
                    "gap_mph": (
                        nearest_rival.best_speed_mph
                        - self.campaign.best_measured_mile_speed_mph
                    ),
                }
                if nearest_rival is not None
                else None
            ),
            "headlines": list(self.campaign.world.headlines),
            "reactions": list(self.campaign.world.reactions),
        }

    def garage_summary(self):
        """Return a read-only, JSON-serialisable snapshot of the garage."""
        vehicles = []
        for entry in self.campaign.garage.vehicles:
            vehicle = build_vehicle_from_garage_entry(entry)
            if vehicle.brakes is None:
                raise ValueError("garage vehicle must have a brake system")
            vehicles.append(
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
                    "tyre_grip_factor": vehicle.tyre_grip_factor,
                    "workshop_action": entry.workshop_action,
                    "workshop_turns_total": entry.workshop_turns_total,
                    "workshop_turns_remaining": entry.workshop_turns_remaining,
                    "unavailable_reason": management.vehicle_unavailable_reason(entry),
                }
            )

        record_attempt_active = self.campaign.record_attempt is not None
        return {
            "cash": self.campaign.team.cash,
            "record_attempt_active": record_attempt_active,
            "can_design_vehicle": not record_attempt_active,
            "under_construction": [
                {
                    "vehicle_name": project.vehicle.vehicle_name,
                    "complexity": project.complexity,
                    "turns_total": project.turns_total,
                    "turns_completed": project.turns_total - project.turns_remaining,
                    "turns_remaining": project.turns_remaining,
                }
                for project in self.campaign.vehicle_construction
            ],
            "vehicles": vehicles,
        }

    def vehicle_test_summary(self, vehicle_name):
        """Return vehicle and ordinary test-session details without changing state."""
        campaign = self.campaign
        entry = next(
            (item for item in campaign.garage.vehicles
             if item.vehicle_name == vehicle_name),
            None,
        )
        if entry is None:
            raise ValueError(f"unknown or inactive vehicle: {vehicle_name}")

        vehicle = build_vehicle_from_garage_entry(entry)
        if vehicle.brakes is None:
            raise ValueError("garage vehicle must have a brake system")
        return {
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
            "tests_this_session": campaign.tests_this_session,
            "tests_remaining": management.session_runs_remaining(campaign),
            "venues": [
                {
                    "track_id": track_id,
                    "name": track.name,
                    "length_miles": track.length_miles,
                    "friction_factor": track.friction_factor,
                    "estimated_cost_gbp": management.calculate_session_run_cost(
                        campaign, track
                    ),
                }
                for track_id, track in tracks.available_tracks(
                    campaign.current_year
                ).items()
            ],
        }

    def run_test(self, vehicle_name, track_id):
        """Run one ordinary campaign test, persist it, and return a snapshot."""
        campaign = self.campaign
        entry = next(
            (item for item in campaign.garage.vehicles
             if item.vehicle_name == vehicle_name),
            None,
        )
        if entry is None:
            raise ValueError(f"unknown or inactive vehicle: {vehicle_name}")
        track = tracks.available_tracks(campaign.current_year).get(track_id)
        if track is None:
            raise ValueError(f"unknown or unavailable track: {track_id}")

        execution = execute_campaign_test(
            self.campaign,
            entry,
            track,
        )
        self.save()

        result = execution.simulation_result
        outcome = execution.outcome
        report = execution.report
        return {
            "vehicle_name": entry.vehicle_name,
            "track_name": track.name,
            "charged_cost_gbp": execution.charged_cost_gbp,
            "run": {
                "status": report.run_status,
                "completed": report.completed,
                "measured_mile_speed_mph": result.measured_mile_speed_mph,
                "peak_speed_mph": result.peak_speed_mph,
                "total_time_seconds": result.total_time_seconds,
                "average_acceleration_g": result.average_acceleration_g,
                "average_deceleration_g": result.average_deceleration_g,
            },
            "outcome": {
                "failed": outcome.failed,
                "repaired": outcome.repaired,
                "failure_probability": outcome.failure_probability,
                "failure_name": (
                    outcome.failure_type.name if outcome.failure_type else None
                ),
            },
            "condition": {
                "condition": entry.condition,
                "wear": entry.wear,
                "damage": entry.damage,
                "garage_return_required": execution.garage_return_required,
            },
            "debrief": {
                "problem": report.diagnosis.problem,
                "evidence": report.diagnosis.evidence,
                "research_branch": report.research_branch,
                "recommendations": list(report.recommendations),
                "comparison": report.comparison,
                "target_assessment": report.target_assessment,
            },
            "run_note": execution.run_note,
        }

    def vehicle_builder_summary(self):
        """Return the available vehicle-builder choices without changing state."""
        research = self.campaign.research
        return {
            "can_design_vehicle": self.campaign.record_attempt is None,
            "suggested_name": management.next_vehicle_name(self.campaign),
            "cash": self.campaign.team.cash,
            "current_year": self.campaign.current_year,
            "aerodynamics": {
                "researched_technology_ids": list(research.aerodynamics_technology),
                "drag_reduction": aerodynamics_effects(
                    research.aerodynamics_technology
                )["drag_reduction"],
            },
            "chassis": [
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
                for item in available_chassis(research.chassis_technology)
            ],
            "engines": [
                {
                    "name": item.name,
                    "power_hp": item.power_hp,
                    "purchase_cost_gbp": item.purchase_cost_gbp,
                    "reliability": item.reliability,
                }
                for item in available_engines(research.engine_technology)
            ],
            "brakes": [
                {
                    "name": item.name,
                    "max_braking_g": item.max_braking_g,
                    "cost_gbp": item.cost_gbp,
                }
                for item in available_brakes(
                    self.campaign.current_year, research.brake_technology
                )
            ],
        }

    def available_gearboxes_for_engine(self, engine_name):
        """Return compatible, unlocked gearboxes for a stock catalogue engine."""
        if engine_name not in AVAILABLE_ENGINES:
            raise ValueError(f"unknown engine: {engine_name}")
        return [
            {
                "name": gearbox.name,
                "gear_count": gearbox.gear_count,
                "efficiency": gearbox.efficiency,
                "cost_gbp": gearbox.cost_gbp,
                "max_power_hp": (
                    gearbox.max_power_hp if isfinite(gearbox.max_power_hp) else None
                ),
            }
            for gearbox in available_transmissions(
                AVAILABLE_ENGINES[engine_name],
                self.campaign.research.gearbox_technology,
            )
        ]

    def vehicle_build_quote(
        self, chassis_id, engine_name, gearbox_name, brakes_name, vehicle_name=None
    ):
        """Quote a stock vehicle design without changing or saving the campaign."""
        campaign = self.campaign
        if campaign.record_attempt is not None:
            raise ValueError("finish the official record attempt before designing a vehicle")

        research = campaign.research
        chassis = next(
            (item for item in available_chassis(research.chassis_technology)
             if item.chassis_id == chassis_id),
            None,
        )
        if chassis is None:
            raise ValueError(f"unknown or unavailable chassis: {chassis_id}")
        engine = next(
            (item for item in available_engines(research.engine_technology)
             if item.name == engine_name),
            None,
        )
        if engine is None:
            raise ValueError(f"unknown or unavailable engine: {engine_name}")
        gearbox = next(
            (item for item in available_transmissions(engine, research.gearbox_technology)
             if item.name == gearbox_name),
            None,
        )
        if gearbox is None:
            raise ValueError(f"unknown or unavailable gearbox: {gearbox_name}")
        brakes = next(
            (item for item in available_brakes(campaign.current_year, research.brake_technology)
             if item.name == brakes_name),
            None,
        )
        if brakes is None:
            raise ValueError(f"unknown or unavailable brakes: {brakes_name}")

        if vehicle_name is None:
            vehicle_name = management.next_vehicle_name(campaign)
        elif isinstance(vehicle_name, str):
            vehicle_name = vehicle_name.strip()
        else:
            raise ValueError("vehicle name must be a string")
        if not vehicle_name:
            raise ValueError("vehicle name is required")
        owned_vehicles = (
            campaign.garage.vehicles
            + campaign.garage.museum
            + [project.vehicle for project in campaign.vehicle_construction]
        )
        if any(entry.vehicle_name.casefold() == vehicle_name.casefold()
               for entry in owned_vehicles):
            raise ValueError("vehicle name is already in use")

        entry = management.GarageVehicle(
            vehicle_name=vehicle_name,
            chassis_id=chassis.chassis_id,
            engine_name=engine.name,
            gearbox_name=gearbox.name,
            brakes_name=brakes.name,
            aerodynamics_technology=tuple(research.aerodynamics_technology),
        )
        vehicle = build_vehicle_from_garage_entry(entry)
        if vehicle.brakes is None:
            raise ValueError("garage vehicle must have a brake system")

        cost = management.vehicle_replacement_cost(entry)
        complexity = management.vehicle_construction_complexity(entry)
        return {
            "vehicle_name": vehicle_name,
            "chassis_id": chassis.chassis_id,
            "chassis_name": chassis.name,
            "engine_name": vehicle.engine.name,
            "engine_power_hp": vehicle.engine.power_hp,
            "gearbox_name": vehicle.gearbox.name,
            "brakes_name": vehicle.brakes.name,
            "aerodynamics_technology": list(entry.aerodynamics_technology),
            "drag_reduction": aerodynamics_effects(entry.aerodynamics_technology)[
                "drag_reduction"
            ],
            "mass_kg": vehicle.mass,
            "drag_coefficient": vehicle.cd,
            "frontal_area_m2": vehicle.area,
            "tyre_grip_factor": vehicle.tyre_grip_factor,
            "total_cost_gbp": cost,
            "complexity": complexity,
            "build_turns": complexity,
            "current_cash": campaign.team.cash,
            "remaining_cash": round(campaign.team.cash - cost, 2),
        }

    def build_vehicle(
        self, chassis_id, engine_name, gearbox_name, brakes_name, vehicle_name
    ):
        """Validate, queue, and persist construction of a stock vehicle."""
        quote = self.vehicle_build_quote(
            chassis_id, engine_name, gearbox_name, brakes_name, vehicle_name
        )
        entry = management.GarageVehicle(
            vehicle_name=quote["vehicle_name"],
            chassis_id=quote["chassis_id"],
            engine_name=quote["engine_name"],
            gearbox_name=quote["gearbox_name"],
            brakes_name=quote["brakes_name"],
            aerodynamics_technology=tuple(quote["aerodynamics_technology"]),
        )
        vehicle = build_vehicle_from_garage_entry(entry)
        cash_before = self.campaign.team.cash
        construction_before = list(self.campaign.vehicle_construction)
        try:
            project = management.build_vehicle(
                self.campaign, entry, quote["total_cost_gbp"], vehicle=vehicle
            )
        except ValueError:
            self.campaign.team.cash = cash_before
            self.campaign.vehicle_construction[:] = construction_before
            raise
        self.save()
        return project

    def select_development_program(self, program_id):
        """Select and persist the major development programme for the current era."""
        result = management.select_development_program(
            self.campaign,
            program_id,
        )
        self.save()
        return result

    def start_research_project(self, branch, technology_id):
        """Start and persist an engineering research project."""
        project = management.start_engineering_project(
            self.campaign,
            branch,
            technology_id,
        )
        self.save()
        return project

    def research_summary(self):
        """Return a read-only, JSON-serialisable snapshot of research."""
        research = self.campaign.research
        branches = {
            "Engine": (
                ENGINE_TECHNOLOGY_TREE,
                "engine_technology",
                ("chassis_technology", "aerodynamics_technology"),
                "engine",
            ),
            "Chassis": (
                CHASSIS_TECHNOLOGY_TREE,
                "chassis_technology",
                ("aerodynamics_technology",),
                "chassis",
            ),
            "Aerodynamics": (
                AERODYNAMICS_TECHNOLOGY_TREE,
                "aerodynamics_technology",
                ("chassis_technology",),
                "aerodynamics",
            ),
            "Gearbox": (
                GEARBOX_TECHNOLOGY_TREE,
                "gearbox_technology",
                ("chassis_technology",),
                "gearbox",
            ),
            "Tyres": (
                TYRE_TECHNOLOGY_TREE,
                "tyre_technology",
                ("chassis_technology",),
                "tyre",
            ),
            "Brakes": (
                BRAKE_TECHNOLOGY_TREE,
                "brake_technology",
                ("chassis_technology",),
                "brake",
            ),
        }
        active_projects = {
            project.technology_id: project
            for project in self.campaign.engineering_projects
        }
        branch_summaries = {}
        for branch_name, (
            tree,
            researched_attribute,
            shared_attributes,
            branch_key,
        ) in branches.items():
            researched = set(getattr(research, researched_attribute))
            combined_researched = set(researched)
            for attribute in shared_attributes:
                combined_researched.update(getattr(research, attribute))

            technologies = []
            for technology in tree:
                project = active_projects.get(technology.technology_id)
                prerequisites_met = set(technology.prerequisites).issubset(
                    combined_researched
                )
                if technology.technology_id in researched:
                    status = "COMPLETE"
                elif project is not None:
                    status = "IN PROGRESS"
                elif (
                    technology.era == self.campaign.current_era
                    and technology.era not in self.campaign.development_programs
                    and prerequisites_met
                ):
                    status = "PROGRAM REQUIRED"
                elif (
                    prerequisites_met
                    and not (
                        technology.era == self.campaign.current_era
                        and technology.era
                        not in self.campaign.development_programs
                    )
                ):
                    status = "AVAILABLE"
                else:
                    status = "LOCKED"

                project_cost, project_turns = management.engineering_project_terms(
                    self.campaign, branch_key, technology
                )
                technologies.append(
                    {
                        "technology_id": technology.technology_id,
                        "name": technology.name,
                        "era": technology.era,
                        "description": technology.description,
                        "status": status,
                        "effective_project_cost": project_cost,
                        "effective_project_turns": project_turns,
                        "engineers_required": technology.engineers_required,
                    }
                )
            branch_summaries[branch_name] = {
                "branch_key": branch_key,
                "technologies": technologies,
            }

        return {
            "current_era": self.campaign.current_era,
            "available_engineers": self.campaign.available_engineers,
            "total_engineers": self.campaign.team.engineers,
            "cash": self.campaign.team.cash,
            "selected_development_program": self.campaign.development_programs.get(
                self.campaign.current_era
            ),
            "development_programs": [
                {
                    "program_id": program_id,
                    "name": program["name"],
                    "description": program["description"],
                }
                for program_id, program in management.DEVELOPMENT_PROGRAMS.items()
            ],
            "active_engineering_projects": [
                {
                    "branch": project.branch,
                    "technology_id": project.technology_id,
                    "name": TECHNOLOGY_NAME_BY_ID[project.technology_id],
                    "turns_total": project.turns_total,
                    "turns_remaining": project.turns_remaining,
                    "engineers_required": project.engineers_required,
                    "specialists": list(project.specialists),
                }
                for project in self.campaign.engineering_projects
            ],
            "branches": branch_summaries,
        }
