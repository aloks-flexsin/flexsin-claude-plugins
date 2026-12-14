"""Project memory pages (decision record 0013, phases 3 and 4): the brief, search, one entry, the forms that record and
change entries, and the handover of what someone who left held.

- `GET /projects/<slug>/knowledge` (any member): the brief (knowledge_brief.brief), the open handover, and a search
  with kind and state filters (`q`, `kind`, `state`). Opening it is a contact: due reminders run
  (knowledge_handover.remind_due).
- `GET .../knowledge/brief.md` (any member): the brief as text/markdown, to paste into a session or a document.
- `GET .../knowledge/<n>` (any member): one entry with its fields, relations and earlier versions.
- `GET|POST .../knowledge/new` (developers and above; `?kind=` picks the fields), `GET|POST .../knowledge/<n>/edit`,
  `POST .../knowledge/<n>/link`, `POST .../knowledge/<n>/supersede` (asks first): the same rules as the MCP tools
  (record_knowledge, edit_knowledge, link_knowledge, supersede_knowledge). A viewer's POST is a 404.
- `POST .../knowledge/handover/<id>` (managers and above): give an item to a member or accept it (resolve_handover).
- `GET /projects/<slug>/requirements` (any member; decision record 0015, requirements.py): the Requirements tab with
  the register (every requirement; `?finding=` keeps one finding), the baselines and the coverage of the approved one.
  `POST .../requirements/baseline/<version>/approve` (managers and above, else 403): approve a draft baseline
  (decide_baseline).
"""
from flask import Blueprint, Response, abort, g, redirect, render_template, request, url_for

from . import accounts, auth, knowledge, knowledge_brief, knowledge_handover, projects, requirements, ui
from .access import project_access
from .db import get_db

bp = Blueprint("knowledge", __name__)

WRITE_ROLE = knowledge.RECORD_ROLE


def _form_fields(kind):
    return {a: request.form.get("f_" + a, "") for a in knowledge.KINDS[kind]["attrs"]}


def _owner_from_form(db):
    email = (request.form.get("owner") or "").strip()
    if not email:
        return None
    who = accounts.find_by_email(db, email)
    if who is None:
        raise knowledge.KnowledgeError("no account %s" % email)
    return who


def _members(db):
    return [m for m in projects.members(db, g.project["id"]) if not m["disabled"]]


@bp.get("/projects/<slug>/knowledge")
@project_access("viewer")
def knowledge_page(slug):
    return _knowledge_page()


def _knowledge_page(error=None, status=200):
    db, moment = get_db(), auth.now()
    knowledge_handover.remind_due(db, g.project, moment)
    q = (request.args.get("q") or "").strip()[:200]
    kind = request.args.get("kind") if request.args.get("kind") in knowledge.KINDS else None
    state = (request.args.get("state") or "").strip()[:20] or None
    searching = bool(q or kind or state)
    found = [knowledge.view(r) for r in knowledge.search(db, g.project, q or None, kind, state)] if searching else []
    return render_template("knowledge.html", project=g.project, brief=knowledge_brief.brief(db, g.project, moment),
                           found=found, searching=searching, q=q, kind=kind, state=state, kinds=knowledge.KINDS,
                           can_record=knowledge.can_record(g.project_role),
                           can_hand_over=projects.allows(g.project_role, knowledge_handover.RESOLVE_ROLE),
                           members=_members(db), error=error), status


@bp.get("/projects/<slug>/knowledge/brief.md")
@project_access("viewer")
def brief_markdown(slug):
    b = knowledge_brief.brief(get_db(), g.project, auth.now())
    return Response(knowledge_brief.markdown(b), mimetype="text/markdown")


def _entry_page(number, error=None, status=200):
    db = get_db()
    try:
        entry = knowledge.get(db, g.project, number)
    except knowledge.KnowledgeError:
        abort(404)
    row = knowledge.node(db, g.project, number)
    return render_template("knowledge_entry.html", project=g.project, e=entry, error=error,
                           can_change=knowledge.can_change(g.project_role, g.account, row),
                           can_record=knowledge.can_record(g.project_role), rels=knowledge.RELS), status


@bp.get("/projects/<slug>/knowledge/<int:number>")
@project_access("viewer")
def entry_page(slug, number):
    return _entry_page(number)


def _form_page(kind, form, number=None, error=None, status=200):
    return render_template("knowledge_form.html", project=g.project, kind=kind, kinds=knowledge.KINDS, form=form,
                           number=number, error=error, members=_members(get_db())), status


@bp.get("/projects/<slug>/knowledge/new")
@project_access(WRITE_ROLE)
def entry_new(slug):
    kind = request.args.get("kind") if request.args.get("kind") in knowledge.RECORDABLE else "decision"
    return _form_page(kind, {"fields": {}, "state": ""})


@bp.post("/projects/<slug>/knowledge/new")
@project_access(WRITE_ROLE)
def entry_add(slug):
    db = get_db()
    kind = request.form.get("kind") if request.form.get("kind") in knowledge.RECORDABLE else "note"
    form = {"title": request.form.get("title", ""), "body": request.form.get("body", ""), "fields": _form_fields(kind),
            "owner": request.form.get("owner", ""), "state": request.form.get("state", "")}
    try:
        row = knowledge.record(db, g.project, g.account, kind, form["title"], auth.now(), body=form["body"],
                               attrs=form["fields"], owner=_owner_from_form(db), state=form["state"] or None,
                               role=g.project_role)
    except knowledge.KnowledgeError as exc:
        return _form_page(kind, form, error=str(exc), status=400)
    return redirect(url_for("knowledge.entry_page", slug=slug, number=row["number"]))


@bp.get("/projects/<slug>/knowledge/<int:number>/edit")
@project_access(WRITE_ROLE)
def entry_edit_page(slug, number):
    db = get_db()
    row = knowledge.node(db, g.project, number) or abort(404)
    v = knowledge.view(row)
    return _form_page(v["kind"], {"title": v["title"], "body": v["body"], "fields": v["fields"], "owner": v["owner"] or "",
                                  "state": v["state"], "reason": ""}, number=number)


@bp.post("/projects/<slug>/knowledge/<int:number>/edit")
@project_access(WRITE_ROLE)
def entry_edit(slug, number):
    db = get_db()
    row = knowledge.node(db, g.project, number) or abort(404)
    kind = row["kind"]
    form = {"title": request.form.get("title", ""), "body": request.form.get("body", ""), "fields": _form_fields(kind),
            "owner": request.form.get("owner", ""), "state": request.form.get("state", ""),
            "reason": request.form.get("reason", "")}
    try:
        knowledge.edit(db, g.project, g.account, g.project_role, number, auth.now(), form["reason"], title=form["title"],
                       body=form["body"], attrs=form["fields"], state=form["state"] or None,
                       owner=_owner_from_form(db))
    except knowledge.KnowledgeError as exc:
        return _form_page(kind, form, number=number, error=str(exc), status=exc.status if exc.status != 404 else 400)
    return redirect(url_for("knowledge.entry_page", slug=slug, number=number))


@bp.post("/projects/<slug>/knowledge/<int:number>/link")
@project_access(WRITE_ROLE)
def entry_link(slug, number):
    db = get_db()
    knowledge.node(db, g.project, number) or abort(404)
    try:
        knowledge.link(db, g.project, g.account, g.project_role, "K-%d" % number, request.form.get("rel", ""),
                       request.form.get("to", "").strip(), auth.now())
    except knowledge.KnowledgeError as exc:
        return _entry_page(number, str(exc), 400)
    return redirect(url_for("knowledge.entry_page", slug=slug, number=number))


@bp.post("/projects/<slug>/knowledge/<int:number>/supersede")
@project_access(WRITE_ROLE)
def entry_supersede(slug, number):
    db = get_db()
    knowledge.node(db, g.project, number) or abort(404)
    by = (request.form.get("by") or "").strip().lstrip("Kk-")
    if not by.isdigit():
        return _entry_page(number, "Give the number of the entry that replaces this one (K-<n>).", 400)
    if not ui.confirmed():
        return ui.confirm_page("Mark K-%d as replaced by K-%s?" % (number, by),
                               "It stays readable, marked superseded, with your reason.", "Supersede",
                               url_for("knowledge.entry_page", slug=slug, number=number))
    try:
        knowledge.supersede(db, g.project, g.account, g.project_role, number, int(by), auth.now(),
                            request.form.get("reason", ""))
    except knowledge.KnowledgeError as exc:
        return _entry_page(number, str(exc), 400)
    return redirect(url_for("knowledge.entry_page", slug=slug, number=number))


@bp.get("/projects/<slug>/requirements")
@project_access("viewer")
def requirements_page(slug):
    return _requirements_page()


def _requirements_page(error=None, status=200):
    db = get_db()
    finding = request.args.get("finding") if request.args.get("finding") in knowledge.FINDINGS else None
    every = requirements.register(db, g.project)
    shown = [r for r in every if r["finding"] == finding] if finding else every
    counts = {f: sum(1 for r in every if r["finding"] == f) for f in knowledge.FINDINGS}
    return render_template("requirements.html", project=g.project, requirements=shown, total=len(every),
                           finding=finding, findings=knowledge.FINDINGS, counts=counts,
                           baselines=[requirements.baseline_view(b) for b in requirements.baseline_rows(db, g.project)],
                           coverage=requirements.coverage(db, g.project),
                           can_approve=projects.allows(g.project_role, requirements.APPROVE_ROLE),
                           auto=projects.autonomy(g.project) == "auto", error=error), status


@bp.post("/projects/<slug>/requirements/baseline/<int:version>/approve")
@project_access("viewer")
def baseline_approve(slug, version):
    if not projects.allows(g.project_role, requirements.APPROVE_ROLE):
        abort(403)
    try:
        requirements.decide_baseline(get_db(), g.project, g.account, g.project_role, version, auth.now(), via="page")
    except knowledge.KnowledgeError as exc:
        if exc.status == 404:
            abort(404)
        return _requirements_page(str(exc), exc.status)
    return redirect(url_for("knowledge.requirements_page", slug=slug) + "#baseline")


@bp.post("/projects/<slug>/knowledge/handover/<item_id>")
@project_access(knowledge_handover.RESOLVE_ROLE)
def handover_resolve(slug, item_id):
    db = get_db()
    action = request.form.get("action", "")
    to = None
    email = (request.form.get("to") or "").strip()
    if action == "reassign" and email:
        to = accounts.find_by_email(db, email)
    try:
        knowledge_handover.resolve(db, g.project, g.account, g.project_role, item_id, action, auth.now(), to=to,
                                   reason=request.form.get("reason"))
    except knowledge_handover.HandoverError as exc:
        if exc.status == 404:
            abort(404)
        return _knowledge_page(str(exc), exc.status)
    return redirect(url_for("knowledge.knowledge_page", slug=slug) + "#handover")
