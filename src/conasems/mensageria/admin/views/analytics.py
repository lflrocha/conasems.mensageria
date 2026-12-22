import csv,io
from datetime import timedelta
from flask import request,render_template,abort,Response
from ..permissions import permission_required
from ...services.analytics import report,utcnow,METRICS

def register_analytics(bp):
    @bp.get('/analytics/templates')
    @permission_required('analytics.view')
    def analytics_templates():
        today=utcnow().date()
        try: data=report(request.args.get('inicio',(today-timedelta(days=6)).isoformat()),request.args.get('fim',today.isoformat()),request.args.get('template',''),request.args.get('categoria',''))
        except ValueError: abort(400)
        if request.args.get('formato')=='csv':
            out=io.StringIO(); w=csv.writer(out); w.writerow(['Dia UTC','ID template','Nome','Idioma','Categoria',*METRICS,'Consulta UTC'])
            def safe(x): return "'"+x if isinstance(x,str) and x.lstrip().startswith(('=','+','-','@')) else x
            for r in data['rows']: w.writerow([safe(r[k]) for k in ('day','template_id','name','language','category',*METRICS,'fetched_at')])
            return Response('\ufeff'+out.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=analytics.csv'})
        return render_template('analytics/index.html',data=data)
