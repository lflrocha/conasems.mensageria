from datetime import timedelta
from flask import request,render_template,abort,Response
from ..permissions import permission_required
from ...services.analytics import report,utcnow,METRICS
from ...services.report_exports import csv_bytes

def register_analytics(bp):
    @bp.get('/analytics/templates')
    @permission_required('analytics.view')
    def analytics_templates():
        today=utcnow().date()
        try: data=report(request.args.get('inicio',(today-timedelta(days=6)).isoformat()),request.args.get('fim',today.isoformat()),request.args.get('template',''),request.args.get('categoria',''))
        except ValueError: abort(400)
        if request.args.get('formato')=='csv':
            try:
                payload,_=csv_bytes(['Dia UTC','ID template','Nome','Idioma','Categoria',*METRICS,'Consulta UTC'],
                    ([r[k] for k in ('day','template_id','name','language','category',*METRICS,'fetched_at')]
                     for r in data['rows']),delimiter=",")
            except ValueError:
                abort(400,description="Reduza o período da exportação.")
            return Response(payload,mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=analytics.csv','Cache-Control':'no-store'})
        return render_template('analytics/index.html',data=data)
