#!/bin/bash
# 初始化数据库（首次运行）
python3 -c "from app import init_db; init_db()"
# 启动服务（4个工作进程）
gunicorn -w 4 -b 0.0.0.0:5001 app:app
