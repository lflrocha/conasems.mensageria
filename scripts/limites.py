import argparse
import json
from conasems.mensageria.services.messaging_limits import MessagingLimitsService
if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('acao',choices=['status','historico'])
    parser.add_argument('--limit',type=int,default=20)
    args=parser.parse_args()
    service=MessagingLimitsService()
    print(json.dumps(service.status() if args.acao=='status' else service.history(args.limit),indent=2,ensure_ascii=False))
