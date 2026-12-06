"""本地 / 容器启动入口：python run.py 后访问 http://localhost:8000"""

import os

from app.server import create_app

app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    app.run(host="0.0.0.0", port=port, debug=False)
