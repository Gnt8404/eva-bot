from app.bot.routers.menu import _server_text
from app.config import Settings
from app.server.status import ServerStatus


def test_server_text_shows_java_and_bedrock_addresses(settings: Settings) -> None:
    local = settings.model_copy(
        update={
            "server_host": "aetherlyn.mcmod.ru",
            "bedrock_host": "107.161.154.218",
            "bedrock_port": 25758,
        }
    )

    text = _server_text(local, [])

    assert "Java IP: aetherlyn.mcmod.ru" in text
    assert "Bedrock IP: 107.161.154.218 порт 25758." in text
    assert "Статус" not in text
    assert "#server" not in text


def test_server_text_shows_live_online(settings: Settings) -> None:
    status = ServerStatus(
        available=True,
        state="running",
        online=3,
        max_online=20,
        tps=19.8,
    )

    text = _server_text(settings, [], status)

    assert "онлайн 3/20" in text
    assert "TPS 19.8" in text
    assert "Статус" not in text
