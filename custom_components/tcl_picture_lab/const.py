DOMAIN = "tcl_picture_lab"
CONF_ADB_ENTITY = "adb_entity"
CONF_ADB_UNIQUE_ID = "adb_unique_id"
CONF_ADB_ENTRY_ID = "adb_entry_id"
CONF_ENABLE_WRITES = "enable_writes"
CONF_INPUT_MAP = "input_map"
CONF_SIGNAL_SENSOR = "signal_sensor"

LABELS = {
    "backlight": "Iluminação do painel",
    "contrast": "Contraste",
    "black_level": "Nível de preto",
    "hue": "Matiz",
    "saturation": "Saturação",
    "color_temperature": "Temperatura de cor (código)",
    "color_space": "Espaço de cor",
    "picture_mode": "Modo de imagem (código)",
    "blue_light_filter": "Filtro de luz azul (código)",
    "dynamic_contrast": "Contraste dinâmico",
}

OPTIONS = {
    "dynamic_contrast": {0: "Desligado", 1: "Baixo", 2: "Alto"},
    "color_space": {0: "Automático", 1: "Nativo", 2: "Personalizado", 3: "3D LUT"},
}
