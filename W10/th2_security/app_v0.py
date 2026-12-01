# Bản gốc chưa có lớp bảo vệ (điểm xuất phát của TH2)
from flask import Flask

app = Flask(__name__)


@app.post("/items")
def create_item():
    return {"id": 42, "name": "demo"}, 201


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000)
