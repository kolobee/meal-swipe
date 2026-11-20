import asyncio
import json
from collections import OrderedDict
from itertools import count
from time import monotonic

from jsonschema import validate
from jsonschema.exceptions import ValidationError

from app.providers.base import ProviderError
from app.providers.http import Transport, object_json, observed_at


class McpClient:
    def __init__(self, transport: Transport, path="/mcp"):
        self.transport = transport
        self.path = path
        self.headers = {"Accept": "application/json, text/event-stream"}
        self.ids = count(1)
        self.tools = None
        self.init_lock = asyncio.Lock()
        self.cache = OrderedDict()

    async def rpc(self, method, params, *, notification=False):
        body = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            body["id"] = next(self.ids)
        response = await self.transport.request("POST", self.path, headers=self.headers, json=body, attempts=2)
        if method == "initialize" and (session := response.headers.get("Mcp-Session-Id")):
            self.headers["Mcp-Session-Id"] = session
        if notification and response.status_code in (200, 202, 204):
            return {}, observed_at(response)
        if response.status_code == 404:
            if "Mcp-Session-Id" in self.headers:
                self.headers.pop("Mcp-Session-Id")
                self.tools = None
            raise ProviderError("degraded", "Сессия или адрес MCP недоступны")
        if "text/event-stream" in response.headers.get("content-type", ""):
            payload = None
            try:
                for event in response.text.replace("\r\n", "\n").split("\n\n"):
                    data = "\n".join(line[5:].lstrip(" ") for line in event.splitlines() if line.startswith("data:"))
                    if data and (message := json.loads(data)).get("id") == body["id"]:
                        payload = message
                        break
            except (ValueError, AttributeError) as exc:
                raise ProviderError("degraded", "Некорректный SSE ответ MCP") from exc
        else:
            payload = object_json(response)
        if not payload or payload.get("id") != body.get("id"):
            raise ProviderError("degraded", "В ответе MCP нет запрошенного сообщения")
        if error := payload.get("error"):
            raise ProviderError("degraded", f"Ошибка MCP {error.get('code')}")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise ProviderError("degraded", "Некорректный результат MCP")
        return result, observed_at(response)

    async def discover(self):
        async with self.init_lock:
            if self.tools is not None:
                return self.tools
            result, _ = await self.rpc("initialize", {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "MealSwipe", "version": "0.1.0"},
            })
            version = result.get("protocolVersion")
            if version not in ("2025-03-26", "2025-06-18", "2025-11-25"):
                raise ProviderError("degraded", "Неподдерживаемая версия MCP")
            self.headers["MCP-Protocol-Version"] = version
            await self.rpc("notifications/initialized", {}, notification=True)
            tools = {}
            params = {}
            for _ in range(10):
                listing, _ = await self.rpc("tools/list", params)
                if not isinstance(listing.get("tools"), list):
                    raise ProviderError("degraded", "Список инструментов MCP отсутствует")
                tools.update((tool["name"], tool["inputSchema"]) for tool in listing["tools"])
                if not (cursor := listing.get("nextCursor")):
                    self.tools = tools
                    return self.tools
                params = {"cursor": cursor}
            raise ProviderError("degraded", "Список инструментов MCP слишком длинный")

    async def call(self, name, arguments):
        schema = (await self.discover()).get(name)
        if not schema:
            raise ProviderError("unavailable", "Запрошенный инструмент MCP недоступен")
        try:
            validate(instance=arguments, schema=schema)
        except ValidationError as exc:
            raise ProviderError("degraded", "Аргументы не соответствуют текущей схеме MCP") from exc
        key = (name, json.dumps(arguments, sort_keys=True))
        if (cached := self.cache.get(key)) and monotonic() - cached[0] < 180:
            self.cache.move_to_end(key)
            return cached[1]
        result, stamp = await self.rpc("tools/call", {"name": name, "arguments": arguments})
        payload = result.get("structuredContent")
        if not isinstance(payload, dict):
            try:
                content = next(part["text"] for part in result.get("content", []) if part.get("type") == "text")
                payload = json.loads(content)
            except (ValueError, KeyError, StopIteration) as exc:
                raise ProviderError("degraded", "MCP вернул неожиданный формат") from exc
        if not isinstance(payload, dict):
            raise ProviderError("degraded", "MCP вернул неожиданный формат")
        if not result.get("isError") and payload.get("ok") is not False:
            self.cache[key] = (monotonic(), (payload, stamp))
            self.cache.move_to_end(key)
            if len(self.cache) > 150:
                self.cache.popitem(last=False)
        return payload, stamp
