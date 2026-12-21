import json
import os
import time
from pathlib import Path

from config import *
import engine
from recovery import RecoveryBlocked, freeze_project, project_fingerprint


ARMS = ("hnoplan", "hnoqa", "hnorepair")


def artifact_id(record):
    value = record.get("artifact")
    return value if isinstance(value, str) else (value or {}).get("sha256")


def validate_job(job):
    path = ROOT / "hoh-ablation-protocol.json"
    spec = read_json(path)
    if job.get("protocol_sha256") != sha(path):
        raise RecoveryBlocked("HoH ablation protocol changed")
    for name, digest in spec["implementation"].items():
        if sha(CODE / name) != digest:
            raise RecoveryBlocked("HoH ablation implementation changed: " + name)
    if job["arm"] not in ARMS or job["task"] not in spec["tasks"]:
        raise RecoveryBlocked("Undeclared HoH component intervention")
    if job["alias"] != spec["alias"]:
        raise RecoveryBlocked("HoH ablation model changed")
    return spec


def load_prefix(job):
    path = ROOT / "jobs" / job["id"] / "source.json"
    if sha(path) != job["source_sha256"]:
        raise RecoveryBlocked("Frozen HoH source contract changed")
    source = read_json(path)
    checkpoint = Path(source["first_checkpoint"])
    if sha(checkpoint) != source["first_checkpoint_sha256"]:
        raise RecoveryBlocked("First developer checkpoint changed")
    first = read_json(checkpoint)
    developer = Path(source["first_developer"])
    actual = project_fingerprint(developer / "workspace/game")["sha256"]
    if actual != source["first_artifact"] or artifact_id(first) != actual:
        raise RecoveryBlocked("Frozen first game changed")
    document = Path(source["planning_document"])
    if sha(document) != source["planning_document_sha256"]:
        raise RecoveryBlocked("Frozen planning document changed")
    steps = source["public_baseline_passes"]
    if steps not in (1, 2, 3):
        raise RecoveryBlocked("Invalid public repair schedule")
    return source, first, document.read_text()


def repair_prompt(document, step, qa=None):
    instruction = (
        "Use the independent acceptance report below to fix player-visible problems. "
        if qa is not None else
        "Inspect and test the game yourself to fix player-visible problems. "
    )
    return (
        "Repair the existing game in the same conversation. Meet the complete public task at /workspace/task/prompt.md. "
        + instruction
        + "Preserve working mechanics and update real input replay traces. "
        + "This is repair pass " + str(step - 1) + " of at most two.\n\n"
        + document
        + ("\n\n" + json.dumps(qa, ensure_ascii=False) if qa is not None else "")
        + engine.TOOL_NOTE
    )


def checked_developer(record):
    developer = Path(record["developer"])
    if project_fingerprint(developer / "workspace/game")["sha256"] != artifact_id(record):
        raise RecoveryBlocked("A completed ablation artifact changed")
    return developer


def run(job):
    validate_job(job)
    folder = ROOT / "jobs" / job["id"]
    state = read_json(folder / "state.json")
    if state.get("status") == "completed":
        checked_developer(state)
        return state
    alias, arm, task = job["alias"], job["arm"], job["task"]
    condition = alias + "-" + arm
    engine.MODEL = MODELS[alias]
    os.environ.pop("VISRSI_BUNDLE", None)
    os.environ.pop("VISRSI_INPUTS", None)
    state.update(status="running", started_at=state.get("started_at", time.time()))

    def stage(name, **extra):
        state.update(stage=name, updated_at=time.time(), **extra)
        save(folder / "state.json", state)

    if arm in ("hnoqa", "hnorepair"):
        source, original, document = load_prefix(job)
        previous = Path(source["first_developer"])
        steps = 1 if arm == "hnorepair" else source["public_baseline_passes"]
        first = {
            "step": 1, "developer": str(previous), "artifact": source["first_artifact"],
            "qa": None, "public": None, "evidence": None, "final": steps == 1,
            "shared_first_developer": True,
        }
        old = read_json(folder / "pass-1.json")
        if old and old != first:
            raise RecoveryBlocked("Shared ablation checkpoint changed")
        if not old:
            save(folder / "pass-1.json", first)
        record = first
        for step in range(2, steps + 1):
            checkpoint = folder / f"pass-{step}.json"
            record = read_json(checkpoint)
            if record:
                previous = checked_developer(record)
                continue
            stage("self_review_developing", pass_number=step)
            developer, _ = engine.agent(condition, task, step, "developer",
                                        repair_prompt(document, step), previous=previous)
            (developer / "workspace/game").mkdir(parents=True, exist_ok=True)
            digest = freeze_project(developer / "workspace/game", developer / "control/frozen-artifact.json")
            record = {"step": step, "developer": str(developer), "artifact": digest,
                      "qa": None, "public": None, "evidence": None, "final": step == steps}
            save(checkpoint, record)
            previous = developer
    else:
        document = ""
        previous = None
        for step in range(1, 4):
            checkpoint = folder / f"pass-{step}.json"
            record = read_json(checkpoint)
            if record:
                previous = checked_developer(record)
                if record["final"]:
                    break
                continue
            prompt = (
                engine.build_extra_instruction(
                    mode="outer", attempt=1, task_dir=GC / "tasks" / task,
                    previous_best=None, warm_started=False,
                    development_document="", final_iteration=True,
                ) + engine.TOOL_NOTE
                if step == 1 else repair_prompt(
                    document, step, read_json(folder / f"pass-{step-1}.json")["qa"]
                )
            )
            stage("developing_without_planner", pass_number=step)
            developer, _ = engine.agent(condition, task, step, "developer", prompt, previous=previous)
            (developer / "workspace/game").mkdir(parents=True, exist_ok=True)
            digest = freeze_project(developer / "workspace/game", developer / "control/frozen-artifact.json")
            stage("public_capture", pass_number=step)
            evidence = engine.public_evidence(condition, task, step, developer)
            stage("acceptance_qa", pass_number=step)
            qa = engine.tester(condition, task, step, developer, evidence, document)
            final = step == 3 or (qa.get("status") == "pass" and qa.get("repair_required") is False)
            record = {"step": step, "developer": str(developer), "artifact": digest,
                      "qa": qa, "public": read_json(evidence / "public_execution.json"),
                      "evidence": str(evidence), "final": final}
            save(checkpoint, record)
            previous = developer
            if final:
                break

    final_pass = record["step"]
    previous = checked_developer(record)
    stage("grading", final_pass=final_pass, artifact=record["artifact"], developer=str(previous))
    baseline = read_json(ROOT / "jobs" / f"{alias}-h0--{task}" / "state.json")
    reuse = (baseline.get("status") == "completed"
             and artifact_id(baseline) == record["artifact"]
             and baseline.get("score") is not None and baseline.get("judge"))
    if reuse:
        result, judge = baseline, baseline["judge"]
    else:
        result = engine.grade(condition, task, final_pass, previous)
        judge = str(role_run(condition, task, final_pass, "judge"))
    state.update(status="completed", stage="completed", finished_at=time.time(),
                 score=result["score"], categories=result["categories"], judge=judge,
                 artifact=record["artifact"], developer=str(previous), final_pass=final_pass,
                 reused_score="identical-existing-HoH-artifact" if reuse else None,
                 protocol_sha256=job["protocol_sha256"])
    save(folder / "state.json", state)
    return state
