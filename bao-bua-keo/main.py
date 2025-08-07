from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.requests import Request
import json
import uuid

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

# Danh sách phòng chơi: {room_id: [ws1, ws2]}
rooms = {}
# Lựa chọn của người chơi trong mỗi phòng: {room_id: {ws: choice}}
choices = {}

@app.get("/", response_class=HTMLResponse)
async def get(request: Request):
    return templates.TemplateResponse("index.html", {"request": request})

@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    player_id = str(uuid.uuid4())  # Tạo ID duy nhất cho người chơi
    print(f"Người chơi mới kết nối: {player_id}")

    try:
        while True:
            try:
                data = await websocket.receive_json()  # Nhận dữ liệu dạng JSON
                print(f"Received data from player {player_id}: {data}")
                action = data.get("action")

                if action == "create_room":
                    # Tạo phòng mới
                    room_id = str(uuid.uuid4())[:8]  # ID phòng ngắn gọn
                    rooms[room_id] = [websocket]
                    choices[room_id] = {}
                    await websocket.send_json({
                        "type": "room_created",
                        "room_id": room_id,
                        "message": f"Phòng {room_id} đã được tạo. Chia sẻ ID phòng để mời bạn bè!"
                    })
                    print(f"Phòng {room_id} được tạo bởi người chơi {player_id}")

                elif action == "join_room":
                    room_id = data.get("room_id")
                    if not room_id:
                        await websocket.send_json({
                            "type": "error",
                            "message": "ID phòng không hợp lệ!"
                        })
                        continue
                    if room_id not in rooms:
                        await websocket.send_json({
                            "type": "error",
                            "message": f"Phòng {room_id} không tồn tại!"
                        })
                        continue
                    if len(rooms[room_id]) >= 2:
                        await websocket.send_json({
                            "type": "error",
                            "message": f"Phòng {room_id} đã đủ 2 người chơi!"
                        })
                        continue
                    rooms[room_id].append(websocket)
                    choices[room_id][websocket] = None
                    await websocket.send_json({
                        "type": "room_joined",
                        "room_id": room_id,
                        "message": f"Bạn đã tham gia phòng {room_id}."
                    })
                    await broadcast_room_status(room_id)
                    print(f"Người chơi {player_id} tham gia phòng {room_id}")

                elif action == "play":
                    room_id = find_room_for_player(websocket)
                    if not room_id:
                        await websocket.send_json({
                            "type": "error",
                            "message": "Bạn chưa ở trong phòng nào!"
                        })
                        continue
                    choice = data.get("choice")
                    if choice not in ["bao", "bua", "keo"]:
                        await websocket.send_json({
                            "type": "error",
                            "message": "Lựa chọn không hợp lệ!"
                        })
                        continue
                    choices[room_id][websocket] = choice
                    print(f"Người chơi {player_id} chọn: {choice} trong phòng {room_id}")

                    # Khi cả hai người chơi đã chọn
                    if room_id in choices and all(choices[room_id].values()):
                        ws1, ws2 = rooms[room_id]
                        choice1 = choices[room_id][ws1]
                        choice2 = choices[room_id][ws2]

                        result1, result2 = judge(choice1, choice2)

                        # Gửi kết quả
                        await ws1.send_json({
                            "type": "result",
                            "message": f"{result1} (Bạn: {choice1} - Đối thủ: {choice2})",
                            "your_choice": choice1,
                            "opponent_choice": choice2,
                            "result": result1
                        })
                        await ws2.send_json({
                            "type": "result",
                            "message": f"{result2} (Bạn: {choice2} - Đối thủ: {choice1})",
                            "your_choice": choice2,
                            "opponent_choice": choice1,
                            "result": result2
                        })

                        # Reset lựa chọn cho phòng
                        choices[room_id].clear()

            except json.JSONDecodeError as e:
                print(f"Error parsing JSON from player {player_id}: {e}")
                await websocket.send_json({
                    "type": "error",
                    "message": "Dữ liệu không hợp lệ!"
                })
                continue
            except Exception as e:
                print(f"Unexpected error from player {player_id}: {e}")
                await websocket.send_json({
                    "type": "error",
                    "message": "Lỗi không xác định từ server!"
                })
                continue

    except WebSocketDisconnect:
        print(f"Người chơi {player_id} ngắt kết nối")
        remove_player(websocket, player_id)
        await broadcast_room_status_all()

def find_room_for_player(websocket):
    for room_id, players in rooms.items():
        if websocket in players:
            return room_id
    return None

def remove_player(websocket, player_id):
    for room_id, players in list(rooms.items()):
        if websocket in players:
            other_player = players[0] if players[1] == websocket else players[1] if len(players) > 1 else None
            if other_player:
                try:
                    other_player.send_json({
                        "type": "status",
                        "message": "Đối thủ đã ngắt kết nối. Bạn có thể chờ người chơi mới hoặc tạo phòng khác."
                    })
                except:
                    pass
            del rooms[room_id]
            choices.pop(room_id, None)
            print(f"Phòng {room_id} bị xóa do người chơi {player_id} ngắt kết nối")
            break

async def broadcast_room_status(room_id):
    if room_id not in rooms:
        return
    players = rooms[room_id]
    message = f"Phòng {room_id}: {len(players)}/2 người chơi. Hãy chọn Bao, Búa, hoặc Kéo." if len(players) == 2 else f"Phòng {room_id}: Đang chờ người chơi thứ hai..."
    for ws in players:
        try:
            await ws.send_json({"type": "status", "message": message})
        except:
            pass

async def broadcast_room_status_all():
    for room_id, players in rooms.items():
        await broadcast_room_status(room_id)

def judge(p1, p2):
    if p1 == p2:
        return "Hòa", "Hòa"
    rules = {
        "bao": "bua",
        "bua": "keo",
        "keo": "bao"
    }
    if rules[p1] == p2:
        return "Thắng", "Thua"
    else:
        return "Thua", "Thắng"