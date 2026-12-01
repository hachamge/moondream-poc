import json
import urllib.request

class LlamaClient:
    def __init__(
        self,
        model="llama3.2:1b",
        api_url="http://localhost:11434/api/chat",
        timeout=300
    ):
        self.model = model
        self.api_url = api_url
        self.timeout = timeout

    def generate(self, messages):
        payload = {
            "stream": True,
            "model": self.model,
            "messages": messages,
        }

        request = urllib.request.Request(
            self.api_url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}
        )

        with urllib.request.urlopen(
            request,
            timeout=self.timeout
        ) as response:

            for line in response:

                if not line.strip():
                    continue

                data = json.loads(line.decode("utf-8"))

                token = data.get(
                    "message", {}
                ).get("content", "")

                if token:
                    yield token

                if data.get("done"):
                    break

if __name__ == "__main__":
    client = LlamaClient()

    for token in client.generate(messages=[
        {"role": "user", "content": "hello"}
    ]):
        print(token, end="", flush=True)
