from src.wine import config


def test_features_son_once_y_unicas():
    assert len(config.FEATURES) == 11
    assert len(set(config.FEATURES)) == 11


def test_model_uri_usa_alias_champion():
    assert config.MODEL_URI.startswith("models:/")
    assert config.MODEL_URI.endswith(f"@{config.ALIAS_CHAMPION}")
    assert config.MODEL_NAME in config.MODEL_URI


def test_seed_es_entero():
    assert isinstance(config.SEED, int)
