"""vnpy App 定義。也可以加進標準的 vnpy MainEngine：main_engine.add_app(FinBaroApp)。"""
from pathlib import Path

from vnpy.trader.app import BaseApp

from .engine import APP_NAME, FinBaroEngine


class FinBaroApp(BaseApp):
    app_name = APP_NAME
    app_module = "finbaro"
    app_path = Path(__file__).parent
    display_name = "金融氣象局"
    engine_class = FinBaroEngine
    widget_name = "MainWindow"
    icon_name = "finbaro.ico"
