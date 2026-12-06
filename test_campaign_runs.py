"""Tests for the UI-independent ordinary campaign test-run workflow."""

import subprocess
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from campaign_runs import CampaignTestExecution, execute_campaign_test
from engines import PIONEER_SINGLE_CYLINDER
from management import (
    CAMPAIGN_FILE,
    CampaignRecordAttempt,
    CampaignState,
    GarageVehicle,
    MAX_TESTS_PER_SESSION,
)
from reliability import GEAR_FAILURE, MISFIRE, RunOutcome
from tracks import BONNEVILLE_SALT_FLATS, PUBLIC_ROADS


def make_campaign():
    campaign = CampaignState()
    entry = GarageVehicle(
        "Test Car",
        "improvised_chassis",
        PIONEER_SINGLE_CYLINDER.name,
        "2-Speed Transmission",
        "Wooden block brakes",
    )
    campaign.garage.vehicles.append(entry)
    return campaign, entry


SUCCESS = RunOutcome(failure_probability=0.05, failed=False, repaired=False)


def run_campaign_test(campaign, entry, track=PUBLIC_ROADS, outcome=SUCCESS):
    """Execute a run with a deterministic outcome and no file writes."""
    with (
        patch("campaign_runs.resolve_run_failure", return_value=outcome),
        patch("campaign_runs.append_run_log") as run_log,
        patch("campaign_runs.save_record") as record_saver,
    ):
        execution = execute_campaign_test(campaign, entry, track)
    return execution, run_log, record_saver


class ExecuteCampaignTestSuccessTests(unittest.TestCase):
    def test_successful_run_updates_campaign_and_returns_results(self):
        campaign, entry = make_campaign()
        starting_cash = campaign.team.cash

        execution, run_log, record_saver = run_campaign_test(campaign, entry)

        self.assertIsInstance(execution, CampaignTestExecution)
        self.assertEqual(campaign.tests_this_session, 1)
        self.assertEqual(campaign.venues_paid_this_session, [PUBLIC_ROADS.name])
        self.assertEqual(execution.charged_cost_gbp, PUBLIC_ROADS.event_cost_gbp)
        self.assertEqual(
            campaign.team.cash, starting_cash - PUBLIC_ROADS.event_cost_gbp
        )
        self.assertEqual(campaign.completed_runs, 1)
        self.assertEqual(campaign.failed_runs, 0)
        self.assertGreater(entry.wear, 0.0)
        self.assertEqual(entry.damage, 0.0)
        self.assertGreater(
            campaign.best_measured_mile_speed_mph, 0.0
        )
        self.assertGreater(execution.simulation_result.peak_speed_mph, 0.0)
        self.assertEqual(execution.vehicle.name, entry.vehicle_name)
        self.assertIs(execution.track, PUBLIC_ROADS)
        self.assertIs(execution.outcome, SUCCESS)
        self.assertIsNotNone(execution.report)
        self.assertEqual(execution.report.vehicle_name, entry.vehicle_name)
        self.assertTrue(
            execution.run_note.startswith("Completed. Measured mile ")
        )
        self.assertIn("peak", execution.run_note)
        self.assertIn(execution.condition_note, execution.run_note)
        self.assertIn("Condition:", execution.condition_note)
        self.assertFalse(execution.garage_return_required)
        run_log.assert_called_once()
        record_saver.assert_called_once()
        record = record_saver.call_args.args[0]
        self.assertEqual(record.track_name, PUBLIC_ROADS.name)
        self.assertEqual(record.car_name, entry.vehicle_name)
        self.assertEqual(
            record.measured_mile_speed_mph,
            execution.simulation_result.measured_mile_speed_mph,
        )

    def test_second_run_at_same_venue_charges_no_fee(self):
        campaign, entry = make_campaign()
        run_campaign_test(campaign, entry)
        cash_after_first = campaign.team.cash

        execution, _, _ = run_campaign_test(campaign, entry)

        self.assertEqual(execution.charged_cost_gbp, 0)
        self.assertEqual(campaign.team.cash, cash_after_first)
        self.assertEqual(campaign.venues_paid_this_session, [PUBLIC_ROADS.name])
        self.assertEqual(campaign.tests_this_session, 2)
        self.assertEqual(campaign.completed_runs, 2)

    def test_no_campaign_save_file_is_written(self):
        saved_before = CAMPAIGN_FILE.read_bytes() if CAMPAIGN_FILE.exists() else None
        campaign, entry = make_campaign()

        run_campaign_test(campaign, entry)

        saved_after = CAMPAIGN_FILE.read_bytes() if CAMPAIGN_FILE.exists() else None
        self.assertEqual(saved_before, saved_after)


class ExecuteCampaignTestFailureTests(unittest.TestCase):
    def test_failed_run_updates_failed_runs_and_workshop_state(self):
        campaign, entry = make_campaign()
        starting_cash = campaign.team.cash
        failure = RunOutcome(
            failure_probability=0.5,
            failed=True,
            repaired=False,
            failure_type=GEAR_FAILURE,
        )

        execution, run_log, record_saver = run_campaign_test(
            campaign, entry, outcome=failure
        )

        self.assertEqual(campaign.failed_runs, 1)
        self.assertEqual(campaign.completed_runs, 0)
        self.assertTrue(campaign.workshop_repair_pending)
        self.assertTrue(execution.garage_return_required)
        self.assertEqual(
            campaign.team.cash, starting_cash - PUBLIC_ROADS.event_cost_gbp
        )
        self.assertEqual(campaign.tests_this_session, 1)
        self.assertGreater(entry.damage, 0.0)
        self.assertTrue(
            execution.run_note.startswith(
                "ABORTED: Gear failure. Failure probability 50.0%."
            )
        )
        self.assertIn(execution.condition_note, execution.run_note)
        run_log.assert_called_once()
        record_saver.assert_not_called()

    def test_trackside_repaired_failure_keeps_session_open(self):
        campaign, entry = make_campaign()
        repaired_failure = RunOutcome(
            failure_probability=0.3,
            failed=True,
            repaired=True,
            failure_type=MISFIRE,
        )

        execution, _, record_saver = run_campaign_test(
            campaign, entry, outcome=repaired_failure
        )

        self.assertEqual(campaign.failed_runs, 1)
        self.assertFalse(campaign.workshop_repair_pending)
        self.assertFalse(execution.garage_return_required)
        self.assertTrue(execution.outcome.repaired)
        record_saver.assert_not_called()

    def test_heavy_damage_overrides_a_trackside_repair(self):
        campaign, entry = make_campaign()
        entry.damage = 55.0
        repaired_failure = RunOutcome(
            failure_probability=0.4,
            failed=True,
            repaired=True,
            failure_type=GEAR_FAILURE,
        )

        # A gear failure adds at least 8 damage, pushing 55 past the
        # 60-damage threshold that forces a workshop return.
        execution, _, _ = run_campaign_test(
            campaign, entry, outcome=repaired_failure
        )

        self.assertGreaterEqual(entry.damage, 60.0)
        self.assertFalse(execution.outcome.repaired)
        self.assertTrue(campaign.workshop_repair_pending)
        self.assertTrue(execution.garage_return_required)


class ExecuteCampaignTestRejectionTests(unittest.TestCase):
    def assert_rejected(self, campaign, entry, track, message_part):
        before = deepcopy(campaign)
        with (
            patch("campaign_runs.register_test_run") as register,
            patch("campaign_runs.mark_session_venue_paid") as venue,
            patch("campaign_runs.run_simulation") as simulate,
            patch("campaign_runs.append_run_log") as run_log,
            patch("campaign_runs.save_record") as record_saver,
        ):
            with self.assertRaises(ValueError) as raised:
                execute_campaign_test(campaign, entry, track)
        self.assertIn(message_part, str(raised.exception))
        register.assert_not_called()
        venue.assert_not_called()
        simulate.assert_not_called()
        run_log.assert_not_called()
        record_saver.assert_not_called()
        self.assertEqual(campaign, before)

    def test_non_active_garage_vehicle_is_rejected(self):
        campaign, entry = make_campaign()
        for impostor in (deepcopy(entry), GarageVehicle(
            "Outsider",
            "improvised_chassis",
            PIONEER_SINGLE_CYLINDER.name,
            "2-Speed Transmission",
            "Wooden block brakes",
        )):
            with self.subTest(vehicle=impostor.vehicle_name):
                self.assert_rejected(
                    campaign, impostor, PUBLIC_ROADS,
                    "not an active garage vehicle",
                )

    def test_active_record_attempt_is_rejected(self):
        campaign, entry = make_campaign()
        campaign.record_attempt = CampaignRecordAttempt(
            "team_record", entry.vehicle_name, PUBLIC_ROADS.name, 1895, 2
        )
        self.assert_rejected(
            campaign, entry, PUBLIC_ROADS, "record attempt is in progress"
        )

    def test_pending_workshop_repair_is_rejected(self):
        campaign, entry = make_campaign()
        campaign.workshop_repair_pending = True
        self.assert_rejected(
            campaign, entry, PUBLIC_ROADS, "suspended after an incident"
        )

    def test_unavailable_vehicles_are_rejected(self):
        cases = (
            ({"damage": 60.0}, "heavily damaged"),
            ({"damage": 100.0}, "destroyed"),
            (
                {
                    "workshop_action": "Major repair",
                    "workshop_turns_total": 2,
                    "workshop_turns_remaining": 2,
                },
                "Major repair in progress",
            ),
        )
        for attributes, message_part in cases:
            with self.subTest(message=message_part):
                campaign, entry = make_campaign()
                for name, value in attributes.items():
                    setattr(entry, name, value)
                self.assert_rejected(
                    campaign, entry, PUBLIC_ROADS, message_part
                )

    def test_full_test_session_is_rejected(self):
        campaign, entry = make_campaign()
        campaign.tests_this_session = MAX_TESTS_PER_SESSION
        self.assert_rejected(
            campaign, entry, PUBLIC_ROADS, "test session is full"
        )

    def test_historically_unavailable_track_is_rejected(self):
        campaign, entry = make_campaign()
        self.assertLess(
            campaign.current_year, BONNEVILLE_SALT_FLATS.introduced_year
        )
        self.assert_rejected(
            campaign, entry, BONNEVILLE_SALT_FLATS, "not available in"
        )

    def test_insufficient_funds_are_rejected(self):
        campaign, entry = make_campaign()
        campaign.team.cash = PUBLIC_ROADS.event_cost_gbp - 1
        self.assert_rejected(
            campaign, entry, PUBLIC_ROADS, "costs GBP"
        )


class ModuleBoundaryTests(unittest.TestCase):
    def test_module_imports_neither_flask_nor_tkinter(self):
        code = (
            "import sys\n"
            "import campaign_runs\n"
            "loaded = {name.split('.')[0] for name in sys.modules}\n"
            "assert 'flask' not in loaded, 'campaign_runs imported Flask'\n"
            "assert 'tkinter' not in loaded, 'campaign_runs imported Tkinter'\n"
        )
        completed = subprocess.run(
            [sys.executable, "-c", code],
            cwd=Path(__file__).parent,
            capture_output=True,
            text=True,
        )
        self.assertEqual(completed.returncode, 0, completed.stderr)


if __name__ == "__main__":
    unittest.main(verbosity=2)
