from app.routers import conversations as chat_routes


def test_preference_is_scoped_and_removed(client, chat, login, monkeypatch):
    _, _, path = chat
    url = "/me/preferences"
    key = url + "/answer_style"
    client.put(key, json={"value": "concise"}).raise_for_status()
    prompts = []

    def reply(model, messages):
        prompts.append(messages[0]["content"])
        yield "测试回复"

    monkeypatch.setattr(chat_routes, "stream_text", reply)
    for active in (True, False):
        cid = client.post("/conversations", json={"title": "新会话"}).json()["conversation_id"]
        response = client.post(f"/conversations/{cid}/chat/stream", json={"content": "mAP 是什么？"})
        assert '"done"' in response.text
        assert ("回答尽量简短" in prompts[-1]) == active
        if active:
            assert client.get(url).json() == {"answer_style": "concise"}
            client.delete(key).raise_for_status()
    assert client.get(url).json() == {}
    client.put(key, json={"value": "detailed"}).raise_for_status()
    login("guest24")
    assert client.get(path).status_code == 404
    assert client.get(url).json() == {}
