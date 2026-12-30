"""MaaSP MaaFramework AgentServer entry point."""

import sys
from pathlib import Path

from maa.agent.agent_server import AgentServer

_AGENT_DIR = str(Path(__file__).resolve().parent)
if _AGENT_DIR not in sys.path:
    sys.path.insert(0, _AGENT_DIR)

import sp_close  # noqa: E402, F401 - registers SP_CloseGamePC custom action
import sp_coffee  # noqa: E402, F401 - registers SP_CoffeeIdleClear custom action
import sp_gift  # noqa: E402, F401 - registers SP_GiftDailySend custom action
import sp_stamina  # noqa: E402, F401 - registers SP_StaminaDailyPrep custom action


def main() -> None:
    if len(sys.argv) < 2:
        print("Usage: python agent/main.py <socket_id>")
        print("socket_id is provided by MaaFramework / MXU AgentClient.")
        sys.exit(1)

    socket_id = sys.argv[-1]

    AgentServer.start_up(socket_id)
    AgentServer.join()
    AgentServer.shut_down()


if __name__ == "__main__":
    main()
