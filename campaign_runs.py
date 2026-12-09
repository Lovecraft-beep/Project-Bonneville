"""UI-independent ordinary campaign test-run workflow.

This module extracts the ordinary (non-record) campaign test sequence from
the desktop interface so any front end can run it. Official record attempts
remain outside its scope, and persistence stays with the application layer:
``execute_campaign_test`` never saves ``campaign_state.json``.
"""

from dataclasses import dataclass, replace

from condition import condition_failure_multiplier
from diagnostics import append_run_log, create_engineering_report
from management import (
    apply_vehicle_run_condition,
    calculate_session_run_cost,
    complete_failed_run,
    complete_run,
    development_failure_risk_multiplier,
    mark_session_venue_paid,
    register_test_run,
    session_runs_remaining,
    vehicle_unavailable_reason,
)
from records import create_record, save_record
from reliability import resolve_run_failure
from research import gearbox_rating_multiplier
from simulation import run_simulation
from tracks import available_tracks
from vehicle_designer import build_vehicle_from_garage_entry

from diagnostics import EngineeringReport, append_run_log, create_engineering_report
from reliability import RunOutcome, resolve_run_failure
from simulation import SimulationResult, run_simulation
from tracks import Track, available_tracks
from vehicle import Vehicle
@dataclass(frozen=True)
class CampaignTestExecution:
    """The complete outcome of one ordinary campaign test run."""

    vehicle: Vehicle
    track: Track
    simulation_result: SimulationResult
    outcome: RunOutcome
    report: EngineeringReport
    charged_cost_gbp: float
    condition_note: str
    run_note: str
    garage_return_required: bool


def _validate_campaign_test(campaign, garage_entry, track):
    """Reject every predictable error state before campaign state changes."""
    if not any(garage_entry is entry for entry in campaign.garage.vehicles):
        raise ValueError("vehicle is not an active garage vehicle")
    if campaign.record_attempt is not None:
        raise ValueError(
            "an official record attempt is in progress; complete the required "
            "return run before starting an ordinary test"
        )
    if campaign.workshop_repair_pending:
        raise ValueError(
            "the session is suspended after an incident; inspect the car in "
            "the Garage and schedule any necessary repairs before running it again"
        )
    unavailable = vehicle_unavailable_reason(garage_entry)
    if unavailable:
        raise ValueError(unavailable)
    if session_runs_remaining(campaign) <= 0:
        raise ValueError(
            "this turn's test session is full; end the turn to start another"
        )
    if track not in available_tracks(campaign.current_year).values():
        raise ValueError(
            f"{track.name} is not available in {campaign.current_year}"
        )
    cost = calculate_session_run_cost(campaign, track)
    if cost > campaign.team.cash:
        raise ValueError(
            f"this run costs GBP {cost:,.0f}; the campaign has "
            f"GBP {campaign.team.cash:,.0f}"
        )
    return cost


def execute_campaign_test(campaign, garage_entry, track, previous_report=None):
    """Run one ordinary campaign test and return its complete outcome.

    The caller is responsible for persisting the campaign afterwards.
    """
    cost = _validate_campaign_test(campaign, garage_entry, track)
    vehicle = build_vehicle_from_garage_entry(garage_entry)
    register_test_run(campaign)
    mark_session_venue_paid(campaign, track)
    result = run_simulation(
        vehicle,
        track_miles=track.length_miles,
        measured_mile_start=track.measured_mile_start,
        track_friction_factor=track.friction_factor,
        air_density_kg_m3=track.air_density_kg_m3,
        driver_skill=campaign.driver_skill,
        anti_lock_brakes="anti_lock_braking" in campaign.research.brake_technology,
        traction_control="traction_control" in campaign.research.engine_technology,
    )
    outcome = resolve_run_failure(
        vehicle.engine,
        result.peak_speed_mph,
        campaign.team,
        gearbox=vehicle.gearbox,
        brake_fade=any(sample.brake_fade for sample in result.telemetry),
        sponsor_reliability_bonus=campaign.sponsorship.reliability_bonus,
        failure_risk_multiplier=development_failure_risk_multiplier(campaign)
        * condition_failure_multiplier(garage_entry.wear, garage_entry.damage),
        wheel_lock_event_count=getattr(result, "wheel_lock_event_count", 0),
        gearbox_rating_multiplier=gearbox_rating_multiplier(
            campaign.research.gearbox_technology
        ),
    )
    condition_note = apply_vehicle_run_condition(
        campaign, garage_entry, result.peak_speed_mph, outcome
    )
    if outcome.failed and garage_entry.damage >= 60 and outcome.repaired:
        outcome = replace(outcome, repaired=False)
    append_run_log(vehicle, track, result, outcome=outcome)
    if outcome.failed:
        if outcome.failure_type is None:
            raise ValueError("failed run must have a failure type")
        complete_failed_run(campaign, cost)
        run_note = (
            f"ABORTED: {outcome.failure_type.name}. "
            f"Failure probability {outcome.failure_probability:.1%}."
        )
        if not outcome.repaired:
            campaign.workshop_repair_pending = True
    else:
        sponsor_messages = complete_run(
            campaign, cost, result.measured_mile_speed_mph
        )
        run_note = " ".join(
            [
                f"Completed. Measured mile {result.measured_mile_speed_mph:.1f} mph; "
                f"peak {result.peak_speed_mph:.1f} mph."
            ]
            + list(sponsor_messages or ())
        )
        save_record(create_record(vehicle, track, result, campaign))
    run_note += f" {condition_note}"
    report = create_engineering_report(
        vehicle, track, result, campaign, outcome,
        previous_report=previous_report,
    )
    return CampaignTestExecution(
        vehicle=vehicle,
        track=track,
        simulation_result=result,
        outcome=outcome,
        report=report,
        charged_cost_gbp=cost,
        condition_note=condition_note,
        run_note=run_note,
        garage_return_required=outcome.failed and not outcome.repaired,
    )
