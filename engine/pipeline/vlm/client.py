"""Request structured output from one configured vision provider."""
import json
import os
import time
import urllib.error
import urllib.request


def require_api_key(provider=None):
    """Fail before image encoding or any request. No dotenv file is loaded."""
    provider = provider or os.getenv("IMAGE2ROOM_VLM", "gemini")
    if provider not in {"gemini", "openai", "openrouter"}:
        raise ValueError("Set IMAGE2ROOM_VLM to gemini, openai or openrouter")
    variable = provider.upper() + "_API_KEY"
    key = os.getenv(variable, "").strip()
    if not key:
        raise ValueError(f"Set {variable} in the environment for online vision (charges may apply). "
                         "For the keyless example, use its matching photo and --reuse-proposals "
                         "examples/first-room/proposals.json --quality fast.")
    return key


def complete(prompt, images, provider=None, schema=None):
    provider = provider or os.getenv("IMAGE2ROOM_VLM", "gemini")
    defaults = {"gemini": "gemini-3.1-pro-preview", "openai": "gpt-4.1-mini",
                "openrouter": "openai/gpt-4.1-mini"}
    key = require_api_key(provider)
    model = os.getenv("VLM_LAYOUT_MODEL", defaults[provider])
    headers = {"Content-Type": "application/json"}
    parts = []
    for i, image in enumerate(images):
        parts.append({"text": f"View {i}", "type": "text"})
        parts.append({"type": "image_url", "image_url": {"url": "data:image/jpeg;base64,"+image}})
    if provider == "gemini":
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers["x-goog-api-key"] = key
        content = []
        for idx, img in enumerate(images):
            content.extend([{"text": f"View {idx}"}, {"inline_data": {"mime_type": "image/jpeg", "data": img}}])
        payload = {"contents": [{"parts": content+[{"text": prompt}]}],
                   "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1}}
    else:
        base = "https://api.openai.com/v1" if provider == "openai" else "https://openrouter.ai/api/v1"
        url = base+"/chat/completions"
        headers["Authorization"] = "Bearer "+key
        payload = {"model": model, "response_format": {"type": "json_object"},
                   "messages": [{"role": "user", "content": parts+[{"type":"text","text":prompt}]}]}
    if schema:
        if provider == "gemini":
            payload["generationConfig"]["responseJsonSchema"] = schema
        else:
            payload["response_format"] = {"type":"json_schema", "json_schema":{
                "name":"room_review", "schema":schema, "strict":True}}
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=300) as response:
                data = json.load(response)
            break
        except urllib.error.HTTPError as exc:
            if attempt == 2 or exc.code not in (408,429,500,502,503,504):
                raise
        except (TimeoutError, urllib.error.URLError):
            if attempt == 2:
                raise
        time.sleep(2**(attempt+1))
    if provider == "gemini":
        text = "".join(part.get("text","") for part in data["candidates"][0]["content"]["parts"] if not part.get("thought"))
    else:
        text = data["choices"][0]["message"]["content"]
    return json.loads(text), dict(provider=provider, model=model, usage=data.get("usageMetadata",data.get("usage",{})))
