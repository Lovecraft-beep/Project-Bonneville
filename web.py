"""Project Bonneville web adapter."""

import os
from pathlib import Path

from flask import Flask, redirect, render_template, request, url_for
from werkzeug.middleware.proxy_fix import ProxyFix

from application import CampaignApplication


def create_campaign_application():
    """Create the campaign application using an optional deployment data path."""
    campaign_path = os.environ.get("BONNEVILLE_CAMPAIGN_FILE")
    return (
        CampaignApplication(Path(campaign_path))
        if campaign_path
        else CampaignApplication()
    )


app = Flask(__name__)

if os.environ.get("BONNEVILLE_TRUST_PROXY") == "1":
    app.wsgi_app = ProxyFix(app.wsgi_app, x_prefix=1)

campaign_app = create_campaign_application()

@app.get("/health")
def health():
    return "Project Bonneville: OK"


@app.get("/")
def dashboard():
    return render_template(
        "dashboard.html",
        campaign=campaign_app.summary(),
    )


@app.get("/new")
def new_campaign_confirmation():
    return render_template(
        "new_campaign.html",
        campaign=campaign_app.summary(),
    )

@app.post("/new")
def new_campaign():
    campaign_app.new_campaign()
    campaign_app.save()
    return redirect(url_for("dashboard"))

@app.post("/turn")
def end_turn():
    campaign_app.advance_turn()
    return redirect(url_for("dashboard"))

@app.get("/research")
def research():
    return render_template(
        "research.html",
        research=campaign_app.research_summary(),
    )

@app.post("/research/program")
def select_research_program():
    campaign_app.select_development_program(
        request.form["program_id"]
    )
    return redirect(url_for("research"))

@app.post("/research/start")
def start_research_project():
    campaign_app.start_research_project(
        request.form["branch"],
        request.form["technology_id"],
    )
    return redirect(url_for("research"))

@app.get("/garage")
def garage():
    return render_template(
        "garage.html",
        garage=campaign_app.garage_summary(),
    )

@app.get("/garage/design")
def design_vehicle():
    return render_template(
        "vehicle_design.html",
        builder=campaign_app.vehicle_builder_summary(),
    )

@app.get("/garage/design/engine")
def design_vehicle_engine():
    builder = campaign_app.vehicle_builder_summary()
    chassis_id = request.args["chassis_id"]

    chassis = next(
        (
            item
            for item in builder["chassis"]
            if item["chassis_id"] == chassis_id
        ),
        None,
    )
    if chassis is None:
        return "Unknown chassis", 400

    return render_template(
        "vehicle_design_engine.html",
        builder=builder,
        chassis=chassis,
    )

@app.get("/garage/design/gearbox")
def design_vehicle_gearbox():
    builder = campaign_app.vehicle_builder_summary()

    chassis_id = request.args["chassis_id"]
    engine_name = request.args["engine_name"]

    chassis = next(
        (
            item
            for item in builder["chassis"]
            if item["chassis_id"] == chassis_id
        ),
        None,
    )
    if chassis is None:
        return "Unknown chassis", 400

    engine = next(
        (
            item
            for item in builder["engines"]
            if item["name"] == engine_name
        ),
        None,
    )
    if engine is None:
        return "Unknown engine", 400

    gearboxes = campaign_app.available_gearboxes_for_engine(engine_name)

    return render_template(
        "vehicle_design_gearbox.html",
        chassis=chassis,
        engine=engine,
        gearboxes=gearboxes,
    )

@app.get("/garage/design/brakes")
def design_vehicle_brakes():
    builder = campaign_app.vehicle_builder_summary()

    chassis_id = request.args["chassis_id"]
    engine_name = request.args["engine_name"]
    gearbox_name = request.args["gearbox_name"]

    chassis = next(
        (
            item
            for item in builder["chassis"]
            if item["chassis_id"] == chassis_id
        ),
        None,
    )
    if chassis is None:
        return "Unknown chassis", 400

    engine = next(
        (
            item
            for item in builder["engines"]
            if item["name"] == engine_name
        ),
        None,
    )
    if engine is None:
        return "Unknown engine", 400

    gearboxes = campaign_app.available_gearboxes_for_engine(engine_name)
    gearbox = next(
        (
            item
            for item in gearboxes
            if item["name"] == gearbox_name
        ),
        None,
    )
    if gearbox is None:
        return "Unknown or incompatible gearbox", 400

    return render_template(
        "vehicle_design_brakes.html",
        builder=builder,
        chassis=chassis,
        engine=engine,
        gearbox=gearbox,
    )

@app.get("/garage/design/confirm")
def design_vehicle_confirm():
    quote = campaign_app.vehicle_build_quote(
        request.args["chassis_id"],
        request.args["engine_name"],
        request.args["gearbox_name"],
        request.args["brakes_name"],
        request.args.get("vehicle_name"),
    )

    return render_template(
        "vehicle_design_confirm.html",
        quote=quote,
    )

@app.post("/garage/design/build")
def build_designed_vehicle():
    campaign_app.build_vehicle(
        request.form["chassis_id"],
        request.form["engine_name"],
        request.form["gearbox_name"],
        request.form["brakes_name"],
        request.form["vehicle_name"],
    )
    return redirect(url_for("garage"))

@app.get("/garage/vehicle")
def garage_vehicle():
    vehicle_name = request.args["name"]

    try:
        vehicle = campaign_app.vehicle_test_summary(vehicle_name)
    except ValueError:
        return "Unknown or inactive vehicle", 404

    return render_template(
        "garage_vehicle.html",
        vehicle=vehicle,
    )

@app.post("/garage/vehicle/test")
def run_vehicle_test():
    result = campaign_app.run_test(
        request.form["vehicle_name"],
        request.form["track_id"],
    )

    return render_template(
        "test_debrief.html",
        result=result,
    )
