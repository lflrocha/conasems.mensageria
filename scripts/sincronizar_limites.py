import json
from conasems.mensageria.services.messaging_limits import MessagingLimitsService
if __name__ == '__main__':
    result = MessagingLimitsService().sync()
    print(json.dumps(result,indent=2,ensure_ascii=False))
    raise SystemExit(0 if result['snapshot']['state']=='ok' else 2)
