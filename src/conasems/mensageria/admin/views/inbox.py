from flask import render_template, request, abort, redirect, url_for, flash, jsonify
from flask_login import current_user
from ...storage import get_connection
from ...services import inbox as service
from ..permissions import permission_required


def filters():
    mode = request.values.get("mode", "received")
    if mode not in ("received","unread","read","all"):
        mode = "received"
    search = request.values.get("search", "").strip()[:200]
    page = max(1, request.values.get("page", 1, type=int))
    return mode,search,page


def register_inbox(bp):
    @bp.get("/atendimento")
    @permission_required("messages.view")
    def inbox():
        mode,search,page = filters()
        contact_id = request.args.get("contact_id",type=int)
        thread_page = max(1,request.args.get("thread_page",1,type=int))
        conn = get_connection()
        try:
            conn.execute("BEGIN")
            listing = service.conversations(conn,search,mode,page)
            conversation = service.thread(conn,contact_id,thread_page) if contact_id else None
            if contact_id and conversation is None:
                abort(404)
            return render_template("inbox/index.html",listing=listing,conversation=conversation,
                                   counts=service.unread_counts(conn),mode=mode,search=search)
        finally:
            conn.rollback()
            conn.close()

    @bp.get("/atendimento/contagem")
    @permission_required("messages.view")
    def inbox_count():
        conn=get_connection()
        try:
            return jsonify(service.unread_counts(conn))
        finally:
            conn.close()

    @bp.post("/atendimento/<int:contact_id>/leitura")
    @permission_required("messages.read")
    def inbox_read(contact_id):
        mode,search,page=filters()
        action=request.form.get("action","")
        watermark=request.form.get("watermark",type=int)
        if watermark is None:
            abort(400)
        try:
            service.set_read_state(contact_id,action,watermark,current_user.id,
                                   current_user.username,request.remote_addr)
        except LookupError:
            abort(404)
        except ValueError as exc:
            flash(str(exc),"warning")
        return redirect(url_for("admin.inbox",contact_id=contact_id,mode=mode,search=search,page=page),code=303)
