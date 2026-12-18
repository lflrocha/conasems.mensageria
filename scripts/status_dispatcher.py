
import json
from conasems.mensageria.services.dispatch_monitor import read_runtime

from conasems.mensageria.dispatcher import (
    DispatcherConfig
)

from conasems.mensageria.services.continuous_dispatch import (
    ContinuousDispatchService
)


def main():

    config = DispatcherConfig()

    service = ContinuousDispatchService()

    result = {
        "configuration": {
            "enabled": config.enabled,
            "interval": config.interval,
            "rate": config.rate,
            "send_interval": config.send_interval
        },
        "operation": service.status(),
        "runtime": read_runtime()
    }

    print(json.dumps(
        result,
        indent=4,
        ensure_ascii=False
    ))


if __name__ == "__main__":
    main()

