"""Tests for the Project Bonneville Flask web adapter."""

import os
from pathlib import Path
import tempfile
import unittest
from copy import deepcopy

from flask import Flask

from flask import Flask
import web
from application import CampaignApplication
from unittest.mock import patch

class WebAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temporary_directory = tempfile.TemporaryDirectory()
        save_path = Path(self.temporary_directory.name) / "campaign.json"

        self.original_campaign_app = web.campaign_app
        web.campaign_app = CampaignApplication(save_path)

        self.client = web.app.test_client()

    def tearDown(self):
        web.campaign_app = self.original_campaign_app
        self.temporary_directory.cleanup()

    def test_health_endpoint(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Project Bonneville", response.data)

    def test_proxy_prefix_generates_prefixed_urls(self):
        from werkzeug.middleware.proxy_fix import ProxyFix

        original_wsgi_app = web.app.wsgi_app
        web.app.wsgi_app = ProxyFix(original_wsgi_app, x_prefix=1)

        try:
            response = self.client.get(
                "/",
                headers={"X-Forwarded-Prefix": "/bonneville"},
            )

            self.assertEqual(response.status_code, 200)
            self.assertIn(b'href="/bonneville/research"', response.data)
            self.assertIn(b'href="/bonneville/garage"', response.data)
            self.assertIn(
                b'href="/bonneville/static/bonneville.css"',
                response.data,
            )

            response = self.client.post(
                "/turn",
                headers={"X-Forwarded-Prefix": "/bonneville"},
            )

            self.assertEqual(response.status_code, 302)
            self.assertEqual(response.location, "/bonneville/")
        finally:
            web.app.wsgi_app = original_wsgi_app

    def test_health_check(self):
        response = self.client.get("/health")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, b"Project Bonneville: OK")

    def test_dashboard_renders_campaign(self):
        response = self.client.get("/")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Campaign", response.data)
        self.assertIn(b"Team", response.data)

    def test_end_turn_redirects_to_dashboard(self):
        before = web.campaign_app.campaign.turn_number

        response = self.client.post("/turn")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/")
        self.assertEqual(
            web.campaign_app.campaign.turn_number,
            before + 1,
        )
    def test_end_turn_advances_persists_and_redirects(self):
        before = web.campaign_app.campaign.turn_number
        save_path = web.campaign_app.save_path

        response = self.client.post("/turn")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/")
        self.assertEqual(web.campaign_app.campaign.turn_number, before + 1)
        self.assertTrue(save_path.exists())

        restored = CampaignApplication(save_path)
        self.assertEqual(
            restored.campaign.turn_number,
            web.campaign_app.campaign.turn_number,
        )
    def test_campaign_state_survives_application_restart(self):
        web.campaign_app.advance_turn()

        expected_turn = web.campaign_app.campaign.turn_number
        expected_campaign_id = web.campaign_app.campaign.campaign_id
        save_path = web.campaign_app.save_path

        restarted_app = CampaignApplication(save_path)

        self.assertEqual(
            restarted_app.campaign.campaign_id,
            expected_campaign_id,
        )
        self.assertEqual(
            restarted_app.campaign.turn_number,
            expected_turn,
        )
    def test_new_campaign_confirmation_is_read_only(self):
        campaign_id = web.campaign_app.campaign.campaign_id
        turn_number = web.campaign_app.campaign.turn_number

        response = self.client.get("/new")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Start a New Campaign?", response.data)
        self.assertEqual(
            web.campaign_app.campaign.campaign_id,
            campaign_id,
        )
        self.assertEqual(
            web.campaign_app.campaign.turn_number,
            turn_number,
        )
    def test_new_campaign_resets_persists_and_redirects(self):
        web.campaign_app.advance_turn()
        old_campaign_id = web.campaign_app.campaign.campaign_id
        save_path = web.campaign_app.save_path

        self.assertGreater(web.campaign_app.campaign.turn_number, 1)

        response = self.client.post("/new")

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/")
        self.assertNotEqual(
            web.campaign_app.campaign.campaign_id,
            old_campaign_id,
        )
        self.assertEqual(web.campaign_app.campaign.turn_number, 1)
        self.assertTrue(save_path.exists())

        restored = CampaignApplication(save_path)
        self.assertEqual(
            restored.campaign.campaign_id,
            web.campaign_app.campaign.campaign_id,
        )
        self.assertEqual(restored.campaign.turn_number, 1)

    def test_research_page_renders_application_research_summary(self):
        response = self.client.get("/research")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Research &amp; Development", response.data)
        self.assertIn(b"Aerodynamics", response.data)
        self.assertIn(b"Engineering Resources", response.data)

    def test_select_research_program_persists_and_redirects(self):
        era = web.campaign_app.campaign.current_era
        save_path = web.campaign_app.save_path

        response = self.client.post(
            "/research/program",
            data={"program_id": "aerodynamic_pioneer"},
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/research")
        self.assertEqual(
            web.campaign_app.campaign.development_programs[era],
            "aerodynamic_pioneer",
        )

        restored = CampaignApplication(save_path)
        self.assertEqual(
            restored.campaign.development_programs[era],
            "aerodynamic_pioneer",
        )

    def test_start_research_project_persists_and_redirects(self):
        web.campaign_app.select_development_program("aerodynamic_pioneer")

        summary = web.campaign_app.research_summary()
        branch = summary["branches"]["Aerodynamics"]
        available = next(
            technology
            for technology in branch["technologies"]
            if technology["status"] == "AVAILABLE"
        )

        response = self.client.post(
            "/research/start",
            data={
                "branch": branch["branch_key"],
                "technology_id": available["technology_id"],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/research")

        self.assertEqual(
            web.campaign_app.campaign.engineering_projects[0].technology_id,
            available["technology_id"],
        )

        restored = CampaignApplication(web.campaign_app.save_path)
        self.assertEqual(
            restored.campaign.engineering_projects[0].technology_id,
            available["technology_id"],
        )

    def test_garage_page_renders_application_garage_summary(self):
        response = self.client.get("/garage")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Garage", response.data)
        self.assertIn(b"Vehicle Department", response.data)
        self.assertIn(b"Active Vehicles", response.data)
        self.assertIn(b"No vehicles in service", response.data)

    def test_vehicle_designer_renders_chassis_choices(self):
        response = self.client.get("/garage/design")

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Vehicle Designer", response.data)
        self.assertIn(b"Step 1 / Chassis", response.data)
        self.assertIn(b"Available Chassis", response.data)

    def test_vehicle_designer_engine_step_renders_selected_chassis(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]

        response = self.client.get(
            "/garage/design/engine",
            query_string={"chassis_id": chassis["chassis_id"]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Step 2 / Engine", response.data)
        self.assertIn(chassis["name"].encode(), response.data)

    def test_vehicle_designer_engine_step_rejects_unknown_chassis(self):
        response = self.client.get(
            "/garage/design/engine",
            query_string={"chassis_id": "definitely-not-a-chassis"},
        )

        self.assertEqual(response.status_code, 400)

    def test_vehicle_designer_gearbox_step_renders_compatible_choices(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]
        engine = builder["engines"][0]

        response = self.client.get(
            "/garage/design/gearbox",
            query_string={
                "chassis_id": chassis["chassis_id"],
                "engine_name": engine["name"],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Step 3 / Gearbox", response.data)
        self.assertIn(chassis["name"].encode(), response.data)
        self.assertIn(engine["name"].encode(), response.data)

        gearboxes = web.campaign_app.available_gearboxes_for_engine(
            engine["name"]
        )
        self.assertTrue(gearboxes)
        self.assertIn(gearboxes[0]["name"].encode(), response.data)

    def test_vehicle_designer_gearbox_step_rejects_unknown_chassis(self):
        builder = web.campaign_app.vehicle_builder_summary()
        engine = builder["engines"][0]

        response = self.client.get(
            "/garage/design/gearbox",
            query_string={
                "chassis_id": "not-a-real-chassis",
                "engine_name": engine["name"],
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_vehicle_designer_gearbox_step_rejects_unknown_engine(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]

        response = self.client.get(
            "/garage/design/gearbox",
            query_string={
                "chassis_id": chassis["chassis_id"],
                "engine_name": "not-a-real-engine",
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_vehicle_designer_brakes_step_renders_choices(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]
        engine = builder["engines"][0]
        gearbox = web.campaign_app.available_gearboxes_for_engine(
            engine["name"]
        )[0]

        response = self.client.get(
            "/garage/design/brakes",
            query_string={
                "chassis_id": chassis["chassis_id"],
                "engine_name": engine["name"],
                "gearbox_name": gearbox["name"],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Step 4 / Brakes", response.data)
        self.assertIn(chassis["name"].encode(), response.data)
        self.assertIn(engine["name"].encode(), response.data)
        self.assertIn(gearbox["name"].encode(), response.data)
        self.assertIn(builder["brakes"][0]["name"].encode(), response.data)

    def test_vehicle_designer_brakes_step_rejects_incompatible_gearbox(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]
        engine = builder["engines"][0]

        response = self.client.get(
            "/garage/design/brakes",
            query_string={
                "chassis_id": chassis["chassis_id"],
                "engine_name": engine["name"],
                "gearbox_name": "not-a-valid-gearbox",
            },
        )

        self.assertEqual(response.status_code, 400)

    def test_vehicle_designer_confirmation_renders_quote(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]
        engine = builder["engines"][0]
        gearbox = web.campaign_app.available_gearboxes_for_engine(
            engine["name"]
        )[0]
        brakes = builder["brakes"][0]

        response = self.client.get(
            "/garage/design/confirm",
            query_string={
                "chassis_id": chassis["chassis_id"],
                "engine_name": engine["name"],
                "gearbox_name": gearbox["name"],
                "brakes_name": brakes["name"],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Step 5 / Confirm", response.data)
        self.assertIn(builder["suggested_name"].encode(), response.data)
        self.assertIn(chassis["name"].encode(), response.data)
        self.assertIn(engine["name"].encode(), response.data)

    def test_vehicle_designer_confirmation_does_not_mutate_campaign(self):
        before = deepcopy(web.campaign_app.campaign)
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]
        engine = builder["engines"][0]
        gearbox = web.campaign_app.available_gearboxes_for_engine(
            engine["name"]
        )[0]
        brakes = builder["brakes"][0]

        response = self.client.get(
            "/garage/design/confirm",
            query_string={
                "chassis_id": chassis["chassis_id"],
                "engine_name": engine["name"],
                "gearbox_name": gearbox["name"],
                "brakes_name": brakes["name"],
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(web.campaign_app.campaign, before)

    def test_vehicle_designer_build_queues_persists_and_redirects(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]
        engine = builder["engines"][0]
        gearbox = web.campaign_app.available_gearboxes_for_engine(
            engine["name"]
        )[0]
        brakes = builder["brakes"][0]

        quote = web.campaign_app.vehicle_build_quote(
            chassis["chassis_id"],
            engine["name"],
            gearbox["name"],
            brakes["name"],
        )

        cash_before = web.campaign_app.campaign.team.cash

        response = self.client.post(
            "/garage/design/build",
            data={
                "chassis_id": chassis["chassis_id"],
                "engine_name": engine["name"],
                "gearbox_name": gearbox["name"],
                "brakes_name": brakes["name"],
                "vehicle_name": quote["vehicle_name"],
            },
        )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.location, "/garage")
        self.assertEqual(
            web.campaign_app.campaign.team.cash,
            cash_before - quote["total_cost_gbp"],
        )
        self.assertEqual(
            len(web.campaign_app.campaign.vehicle_construction),
            1,
        )
        self.assertEqual(
            web.campaign_app.campaign.vehicle_construction[0].vehicle.vehicle_name,
            quote["vehicle_name"],
        )

        restored = CampaignApplication(web.campaign_app.save_path)
        self.assertEqual(len(restored.campaign.vehicle_construction), 1)
        self.assertEqual(
            restored.campaign.vehicle_construction[0].vehicle.vehicle_name,
            quote["vehicle_name"],
        )

    def test_garage_vehicle_page_renders_vehicle_and_venues(self):
        builder = web.campaign_app.vehicle_builder_summary()
        chassis = builder["chassis"][0]
        engine = builder["engines"][0]
        gearbox = web.campaign_app.available_gearboxes_for_engine(
            engine["name"]
        )[0]
        brakes = builder["brakes"][0]

        web.campaign_app.build_vehicle(
            chassis["chassis_id"],
            engine["name"],
            gearbox["name"],
            brakes["name"],
            "Test Special",
        )
        web.campaign_app.advance_turn()

        response = self.client.get(
            "/garage/vehicle",
            query_string={"name": "Test Special"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Test Special", response.data)
        self.assertIn(b"Available Test Venues", response.data)
        self.assertIn(b"Run Test", response.data)

    def test_garage_vehicle_page_rejects_unknown_vehicle(self):
        response = self.client.get(
            "/garage/vehicle",
            query_string={"name": "Not A Car"},
        )

        self.assertEqual(response.status_code, 404)

    def test_vehicle_test_post_renders_engineering_debrief(self):
        result = {
            "vehicle_name": "Test Special",
            "track_name": "Public Roads",
            "charged_cost_gbp": 200,
            "run": {
                "status": "Completed",
                "completed": True,
                "measured_mile_speed_mph": 42.5,
                "peak_speed_mph": 45.0,
                "total_time_seconds": 120.0,
                "average_acceleration_g": 0.08,
                "average_deceleration_g": 0.12,
            },
            "outcome": {
                "failed": False,
                "repaired": False,
                "failure_probability": 0.05,
                "failure_name": None,
            },
            "condition": {
                "condition": "Pristine",
                "wear": 0.5,
                "damage": 0.0,
                "garage_return_required": False,
            },
            "debrief": {
                "problem": "Acceleration limited",
                "evidence": "Test evidence",
                "research_branch": "Engine",
                "recommendations": [
                    "Review engine development.",
                    "Retest the vehicle.",
                ],
                "comparison": "No comparable run yet.",
                "target_assessment": "Not yet record ready.",
            },
            "run_note": "Completed test run.",
        }

        with patch.object(
            web.campaign_app,
            "run_test",
            return_value=result,
        ) as run_test:
            response = self.client.post(
                "/garage/vehicle/test",
                data={
                    "vehicle_name": "Test Special",
                    "track_id": "7",
                },
            )

        self.assertEqual(response.status_code, 200)
        run_test.assert_called_once_with("Test Special", "7")
        self.assertIn(b"Engineering Debrief", response.data)
        self.assertIn(b"Test Special", response.data)
        self.assertIn(b"Public Roads", response.data)
        self.assertIn(b"42.5", response.data)
        self.assertIn(b"Acceleration limited", response.data)

    def test_campaign_application_can_use_deployment_data_path(self):
        with tempfile.TemporaryDirectory() as directory:
            campaign_path = Path(directory) / "campaign.json"

            with patch.dict(
                os.environ,
                {"BONNEVILLE_CAMPAIGN_FILE": str(campaign_path)},
            ):
                deployment_app = web.create_campaign_application()

            self.assertEqual(deployment_app.save_path, campaign_path)

            deployment_app.save()
            self.assertTrue(campaign_path.exists())

if __name__ == "__main__":
    unittest.main()