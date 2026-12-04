import json

from app.core.config import MASK, ConfigManager


def test_config_roundtrip_keeps_unknown_keys(tmp_path):
    cfg = ConfigManager(tmp_path)
    raw = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    raw["download"]["playlist_date_folder"] = True
    raw["download"]["custom_unknown"] = "keep-me"
    raw["proxy"] = {"url": "http://127.0.0.1:7890"}
    (tmp_path / "config.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    cfg = ConfigManager(tmp_path)
    assert cfg.get("download.custom_unknown") == "keep-me"
    assert cfg.get("proxy.url") == "http://127.0.0.1:7890"
    cfg.update({"download": {"max_concurrent": 5}})
    saved = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))
    assert saved["download"]["custom_unknown"] == "keep-me"
    assert saved["proxy"]["url"] == "http://127.0.0.1:7890"
    assert saved["download"]["max_concurrent"] == 5


def test_config_masks_and_restores_secrets(tmp_path):
    cfg = ConfigManager(tmp_path)
    cfg.update(
        {
            "notification": {
                "telegram": {"enabled": True, "bot_token": "123456:abcdefghijklmn", "chat_id": "42"},
                "bark": {"enabled": True, "device_key": "abcdefgh12345678"},
            }
        }
    )
    public = cfg.public_dict()
    assert MASK in public["notification"]["telegram"]["bot_token"]
    assert MASK in public["notification"]["bark"]["device_key"]

    # 前端把脱敏值原样传回，应保留原 token
    cfg.update(
        {
            "notification": {
                "telegram": {"bot_token": public["notification"]["telegram"]["bot_token"], "chat_id": "7"},
            }
        }
    )
    assert cfg.get("notification.telegram.bot_token") == "123456:abcdefghijklmn"
    assert cfg.get("notification.telegram.chat_id") == "7"


def test_config_invalid_section_falls_back(tmp_path):
    raw = {
        "download": {"max_concurrent": "not-a-number"},
        "monitor": {"check_interval_seconds": 120},
    }
    (tmp_path / "config.json").write_text(json.dumps(raw), encoding="utf-8")
    cfg = ConfigManager(tmp_path)
    assert cfg.get("download.max_concurrent") == 3
    assert cfg.get("monitor.check_interval_seconds") == 120


def test_listener_receives_model_and_hot_update(tmp_path):
    cfg = ConfigManager(tmp_path)
    seen = []
    cfg.add_listener(lambda model: seen.append(model.download.max_concurrent))
    cfg.update({"download": {"max_concurrent": 5}})
    assert seen == [5]
