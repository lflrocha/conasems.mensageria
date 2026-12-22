from flask import render_template, request, abort, redirect, url_for, flash, jsonify
from flask_login import current_user
from ...storage import get_connection
from ...services import inbox as service
from ..permissions import permission_required, has_permission
from ...services import inbox_replies, inbox_workflow, inbox_tools, inbox_recovery
from ...exceptions import MensageriaError


def filters():
    mode = "received"
    search = request.values.get("search", "").strip()[:200]
    page = max(1, request.values.get("page", 1, type=int))
    workflow = request.values.get("workflow","open")
    if workflow not in ("all","open","resolved"):
        workflow = "open"
    owner = request.values.get("owner","all")
    if owner not in ("all","mine","unassigned"):
        owner = "all"
    return mode,search,page,workflow,owner


def register_inbox(bp):
    @bp.get("/atendimento")
    @permission_required("messages.view")
    def inbox():
        mode,search,page,workflow,owner = filters()
        contact_id = request.args.get("contact_id",type=int)
        thread_page = max(1,request.args.get("thread_page",1,type=int))
        conn = get_connection()
        try:
            conn.execute("BEGIN")
            listing = inbox_workflow.listing(conn,search,mode,page,workflow,owner,current_user.id)
            conversation = service.thread(conn,contact_id,thread_page) if contact_id else None
            if contact_id and conversation is None:
                abort(404)
            reply = (inbox_replies.view(conn,contact_id,current_user.id)
                     if conversation and has_permission(current_user,"messages.reply") else None)
            quick_replies = inbox_tools.quick_list(conn,active_only=True) if reply and reply["allowed"] else []
            queue_state = inbox_workflow.state(conn,contact_id) if conversation else None
            workflow_actions = (inbox_workflow.actions(queue_state,current_user.id,current_user.role)
                                if queue_state and has_permission(current_user,"messages.workflow") else {})
            assignees = inbox_workflow.users(conn) if workflow_actions.get("assign") else []
            return render_template("inbox/index.html",listing=listing,conversation=conversation,
                                   counts=service.unread_counts(conn),mode=mode,search=search,reply=reply,
                                   workflow=workflow,owner=owner,queue_state=queue_state,quick_replies=quick_replies,
                                   workflow_actions=workflow_actions,assignees=assignees,
                                   queue_counts=inbox_workflow.counts(conn,current_user.id))
        finally:
            conn.rollback()
            conn.close()

    @bp.route("/atendimento/respostas-rapidas",methods=["GET","POST"])
    @permission_required("messages.quick.manage")
    def inbox_quick():
        if request.method=="POST":
            try:
                inbox_tools.change_quick(
                    current_user.id,request.form.get("action",""),
                    request.form.get("item_id",type=int),request.form.get("version",type=int),
                    request.form.get("title",""),request.form.get("body",""),request.remote_addr)
                flash("Resposta rápida atualizada.","success")
            except (ValueError,LookupError,PermissionError) as exc:
                flash(str(exc),"warning")
            return redirect(url_for("admin.inbox_quick"),code=303)
        conn=get_connection()
        try:
            return render_template("inbox/quick.html",items=inbox_tools.quick_list(conn))
        finally:
            conn.close()

    @bp.get("/atendimento/indicadores")
    @permission_required("messages.indicators")
    def inbox_indicators():
        days=request.args.get("days",30,type=int)
        if days not in inbox_tools.PERIODS:
            days=30
        conn=get_connection()
        try:
            conn.execute("BEGIN")
            return render_template("inbox/indicators.html",days=days,
                                   data=inbox_tools.indicators(conn,current_user.id,days))
        finally:
            conn.rollback()
            conn.close()

    @bp.route("/atendimento/revisao",methods=["GET","POST"])
    @permission_required("messages.reply.review")
    def inbox_review():
        page=max(1,request.values.get("page",1,type=int))
        if request.method=="POST":
            try:
                inbox_recovery.review(request.form.get("token",""),request.form.get("status",""),
                    request.form.get("updated_at",""),request.form.get("action",""),
                    request.form.get("note",""),current_user.id,request.remote_addr)
                flash("Revisão concluída sem envio de mensagens.","success")
            except MensageriaError as exc:
                flash(str(exc),"warning")
            return redirect(url_for("admin.inbox_review",page=page),code=303)
        conn=get_connection()
        try:
            conn.execute("BEGIN")
            return render_template("inbox/review.html",data=inbox_recovery.listing(conn,current_user.id,page))
        finally:
            conn.rollback()
            conn.close()

    @bp.get("/atendimento/contagem")
    @permission_required("messages.view")
    def inbox_count():
        conn=get_connection()
        try:
            return jsonify(pending=inbox_workflow.counts(conn,current_user.id)['open'])
        finally:
            conn.close()

    @bp.post("/atendimento/<int:contact_id>/responder")
    @permission_required("messages.reply")
    def inbox_reply(contact_id):
        mode,search,page,workflow,owner=filters()
        try:
            status=inbox_replies.send(
                contact_id,request.form.get("reply_token",""),
                request.form.get("body",""),current_user.id,
                current_user.username,request.remote_addr)
            if status=="accepted":
                flash("Resposta aceita pela Meta. Acompanhe a entrega na conversa.","success")
            elif status=="blocked":
                flash("Resposta bloqueada antes do envio. Confira os controles operacionais.","warning")
            else:
                flash("Resultado não confirmado. Não reenvie; solicite revisão administrativa.","warning")
        except MensageriaError as exc:
            flash(str(exc),"warning")
        return redirect(url_for("admin.inbox",contact_id=contact_id,mode=mode,search=search,page=page,workflow=workflow,owner=owner),code=303)

    @bp.post("/atendimento/<int:contact_id>/fluxo")
    @permission_required("messages.workflow")
    def inbox_flow(contact_id):
        mode, search, page, workflow, owner = filters()
        try:
            inbox_workflow.change(
                contact_id,request.form.get("action",""),
                request.form.get("version",type=int),request.form.get("watermark",type=int),
                current_user.id,request.form.get("assigned_id",type=int),request.remote_addr)
            flash("Atendimento atualizado.","success")
        except LookupError:
            abort(404)
        except PermissionError:
            flash("Ação indisponível para este atendimento.","warning")
        except ValueError as exc:
            flash(str(exc),"warning")
        return redirect(url_for("admin.inbox",contact_id=contact_id,mode=mode,search=search,
                                page=page,workflow=workflow,owner=owner), code=303)

    # A leitura administrativa anterior permanece no histórico; a interface usa exclusivamente o fluxo de atendimento.
