from flask import request,render_template,redirect,url_for,flash,abort
from flask_login import current_user
from ..permissions import permission_required
from ...exceptions import MensageriaError
from ...services.occurrences import listing,detail,review_group,group_preview,STATUSES,CATEGORIES

def register_occurrences(bp):
    @bp.get("/ocorrencias")
    @permission_required("occurrences.view")
    def occurrences():
        try:
            result=listing(request.args,request.args.get("page",1,type=int))
        except MensageriaError as exc:
            flash(str(exc),"warning")
            return redirect(url_for("admin.occurrences"))
        return render_template("occurrences/index.html",result=result,statuses=STATUSES,categories=CATEGORIES)

    @bp.get("/ocorrencias/grupo/<key>")
    @permission_required("occurrences.view")
    def occurrence_group(key):
        try:
            result=group_preview(request.args,key,request.args.get("page",1,type=int))
        except MensageriaError as exc:
            flash(str(exc),"warning")
            return redirect(url_for("admin.occurrences"))
        return render_template("occurrences/group.html",result=result,statuses=STATUSES,categories=CATEGORIES)

    @bp.post("/ocorrencias/grupo/<key>/analisar")
    @permission_required("occurrences.review")
    def occurrence_group_review(key):
        try:
            count=review_group(request.form,key,request.form.get("token",""),current_user.username,request.form.get("reason",""))
        except MensageriaError as exc:
            flash(str(exc),"warning")
            # Mantém os filtros, mas exige uma nova confirmação.
            args={k:request.form[k] for k in ("campaign","set","start","end","status","category","review","code") if k in request.form}
            return redirect(url_for("admin.occurrence_group",key=key,**args))
        flash(f"{count:,}".replace(",",".")+" ocorrências analisadas. Nenhum envio foi alterado.","success")
        args={k:request.form[k] for k in ("campaign","set","start","end","status","category","review","code") if k in request.form}
        return redirect(url_for("admin.occurrences",**args))

    @bp.get("/ocorrencias/<int:recipient_id>")
    @permission_required("occurrences.view")
    def occurrence_detail(recipient_id):
        item=detail(recipient_id)
        if item is None:
            abort(404)
        return render_template("occurrences/detail.html",item=item,statuses=STATUSES,categories=CATEGORIES)
