"""雙擊啟動金融氣象局。"""
import os
import sys

os.chdir(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.getcwd())
from finbaro.__main__ import main

sys.exit(main())
