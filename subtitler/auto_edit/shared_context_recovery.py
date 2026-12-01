"""Use existing cross-owner coordination when a factual recovery outgrows local authority."""

from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import shutil
from tempfile import mkdtemp

from subtitler.artifact_io import write_json_artifact


def editorial_block(run, controller):
    latest = max(controller.glob("**/blocked.json"), key=lambda p: p.stat().st_mtime_ns, default=None)
    if latest:
        failure = run.load(latest)
        if failure.get(
            "category"
        ) == "planning_contract" and "editorial budget exhausted before acceptance:" in failure.get("error", ""):
            return latest
    return None


def finish_publication(root):
    marker = root / "shared-context-recovery/pending.json"
    if not marker.exists():
        return
    relative = Path(json.loads(marker.read_text(encoding="utf8"))["generation"])
    if relative.is_absolute() or ".." in relative.parts or len(relative.parts) != 2:
        raise ValueError("Invalid pending recovery generation")
    generation = (marker.parent / relative).resolve(strict=True)
    if not generation.is_relative_to(marker.parent.resolve()):
        raise ValueError("Pending recovery escaped its workspace")
    ready, old, live = generation / "ready", generation / "previous", root / "local"
    if ready.exists():
        if live.exists():
            live.rename(old)
        try:
            ready.rename(live)
        except OSError:
            old.rename(live)
            raise
    marker.unlink()


def publish(root, staged, changed):
    # Build a complete replacement tree before switching the single live directory.
    def link(src, dst):
        try:
            os.link(src, dst)
        except OSError:
            shutil.copy2(src, dst)

    ready = staged / "ready"
    shutil.copytree(root / "local", ready, copy_function=link)
    for index in changed:
        folder = staged / "local" / f"{index:03}"
        for source in folder.rglob("*"):
            if source.is_file():
                target = ready / source.relative_to(staged / "local")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.unlink(missing_ok=True)
                # The staged copy can be referenced by absolute evidence paths.
                shutil.copy2(source, target)
    marker = root / "shared-context-recovery/pending.json"
    write_json_artifact(marker, dict(generation=str(staged.relative_to(marker.parent))))
    finish_publication(root)


def pending_review(run, folder):
    """Resume a recorded exhausted review directly, rather than replay its turns."""
    path = folder / "context-recovery.json"
    if not path.exists():
        return False
    state = run.load(path)
    if state.get("status") != "needs_review" or state["candidate"].get("missing_context"):
        return False
    if state["candidate"]["continuation_status"] != "sufficient_context":
        return False
    if state.get("input_binding"):
        from subtitler.editorial_context_recovery import request_identity

        installed = dict(packet=run.load(folder / "packet.json"), candidate=run.load(folder / "validated.json"))
        if request_identity(installed) != state["input_binding"]:
            return False
    return editorial_block(run, folder / state["target"] / "motion-controller") is not None


def recover(run, iteration, owners, *, resolve_deferred=None):
    from .canonical_planning import rebound_view
    from .shared_draft_board import coordinate
    from subtitler.editorial_boundary_compile import assert_current_joins

    snapshots, states = {}, {}
    # Immediate neighbors can repair the failed join. Two more on either side
    # supply the same read-only context as normal coordination.
    nearby = sorted({i for owner in owners for i in range(max(0, owner - 3), owner + 4)})
    for index in nearby:
        path = run.ROOT / "local" / f"{index:03}" / "validated.json"
        if not path.exists() and index not in owners:
            continue
        packet, draft = run.load(path.with_name("packet.json")), run.load(path)
        if index in owners:
            state = run.load(path.parent / "context-recovery.json")
            if (
                state["candidate"].get("missing_context")
                or state["candidate"]["continuation_status"] != "sufficient_context"
            ):
                raise ValueError("Shared repair requires resolved source evidence, not an unanswered factual request")
            packet, draft = deepcopy(state["packet"]), deepcopy(state["candidate"])
            controller = path.parent / state["target"] / "motion-controller"
            blocked = editorial_block(run, controller)
            if not blocked:
                raise ValueError("Missing preserved local review findings")
            trace = [
                dict(stage=p.parent.name, result=run.load(p))
                for p in sorted(blocked.parent.glob("[0-9]*-*/result.json"))
            ]
            latest_review = next((step for step in reversed(trace) if step["stage"].endswith("-review")), None)
            packet["context_recovery_review"] = dict(
                role="Resolved factual recovery requires coordinated content repair; not approved",
                review=run.load(blocked),
                latest_rejected_joins=[
                    join for join in latest_review["result"].get("join_judgments", []) if join["decision"] == "repair"
                ]
                if latest_review
                else [],
                trace=trace,
            )
            states[index] = state
        view_path = path.parent / "planner-evidence-handoff/planner-view.json"
        if view_path.exists():
            view = run.load(view_path)
            view = rebound_view(view, dict(frames=view["frames"]), packet)
        else:
            view = deepcopy(packet)
        snapshots[index] = dict(packet=packet, draft=draft, view=view)
    identity = hashlib.sha256(json.dumps(snapshots, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:24]
    target = run.ROOT / "shared-context-recovery" / identity

    def save(name, value):
        run.save(target / name, value)

    save("input.json", dict(owners=owners, snapshots=snapshots))
    coordinated = coordinate(run, iteration, snapshots, target / "board", exhausted=owners)
    from .coordinated_planning import parallel

    staged = Path(mkdtemp(dir=target, prefix="generation-"))
    # Deferred requests read the actual coordinated neighbor selections.
    for path in (run.ROOT / "local").glob("*/validated.json"):
        folder = staged / "local" / path.parent.name
        folder.mkdir(parents=True)
        if path.parent.joinpath("context-recovery.json").exists():
            shutil.copy2(path.parent / "context-recovery.json", folder / "context-recovery.json")
        for review in path.parent.glob("pair-review-*/result.json"):
            dest = folder / review.relative_to(path.parent)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(review, dest)
        for name in ("validated.json", "packet.json"):
            shutil.copy2(path.with_name(name), folder / name)

    def finish(index):
        item = coordinated[index]
        return iteration.plan_prepared(
            index,
            item["packet"],
            item["view"],
            staged / "local" / f"{index:03}",
            initial_candidate=item["draft"],
            controller_folder=target / "owners" / f"{index:03}" / "conversation",
        )

    changed = sorted(i for i in coordinated if i in owners or coordinated[i]["draft"] != snapshots[i]["draft"])
    plans = parallel(run, changed, finish)
    # Coordinating content may introduce a new, bounded factual request, including
    # for an amended neighbor. Collect it against the installed packet and selection.
    deferred = [
        index
        for index, plan in plans.items()
        if plan.get("missing_context") or plan["continuation_status"] != "sufficient_context"
    ]
    for index in deferred:
        if resolve_deferred is None:
            raise ValueError("Coordinated plan requires factual context before completion")
        resolve_deferred(index, staged)
        folder = staged / "local" / f"{index:03}"
        plans[index] = run.load(folder / "validated.json")
        packet = run.load(folder / "packet.json")
        iteration.checked(plans[index], packet, packet["treatment_route"], require_ready=True)
        assert_current_joins(packet, plans[index], required=True)
    for index in changed:
        folder = staged / "local" / f"{index:03}"
        packet, plan = run.load(folder / "packet.json"), plans[index]
        iteration.checked(plan, packet, packet["treatment_route"], require_ready=True)
        assert_current_joins(packet, plan, required=True)
        if index not in owners:
            continue
        state = run.load(folder / "context-recovery.json") if index in deferred else states[index]
        state.update(status="complete", packet=packet, candidate=plan, coordinated_recovery=str(target))
        run.save(folder / "context-recovery.json", state)
    publish(run.ROOT, staged, changed)
    save("complete.json", dict(status="complete", recovered_owners=owners))
    return [dict(unit=i, status="complete", recovery="shared coordination") for i in owners]
