from wine import config

FEATURES_CONTRATO = [
    "fixed_acidity",
    "volatile_acidity",
    "citric_acid",
    "residual_sugar",
    "chlorides",
    "free_sulfur_dioxide",
    "total_sulfur_dioxide",
    "density",
    "ph",
    "sulphates",
    "alcohol",
]


def test_features_son_las_once_del_contrato_en_orden():
    assert config.FEATURES == FEATURES_CONTRATO


def test_nombres_de_mlflow_del_contrato():
    assert config.EXPERIMENT == "wine-premium"
    assert config.MODEL_NAME == "wine-premium-classifier"
    assert config.ALIAS_CHAMPION == "champion"
    assert config.ALIAS_CHALLENGER == "challenger"
    assert config.PRIMARY_METRIC == "test_f1_premium"


def test_objetivo_y_umbral():
    assert config.TARGET == "premium"
    assert config.PREMIUM_THRESHOLD == 7
    assert config.TARGET not in config.FEATURES


def test_model_uri_usa_alias_champion():
    assert config.MODEL_URI.startswith("models:/")
    assert config.MODEL_URI.endswith(f"@{config.ALIAS_CHAMPION}")
    assert config.MODEL_NAME in config.MODEL_URI


def test_seed_es_42():
    assert config.SEED == 42
