"""Direct HTTPS transport pinned to a verified public address."""

import httpx


class PublicHttpsTransport(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.transport = httpx.AsyncHTTPTransport(
            retries=0, limits=httpx.Limits(max_keepalive_connections=0),
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        from deltarag.engine.web_fetch import public_addresses, public_url

        target = public_url(str(request.url))
        if target.scheme != "https":
            raise ValueError("An approved scoped resource must use HTTPS.")
        addresses = await public_addresses(target)
        headers = request.headers.copy()
        headers["Host"] = target.netloc.decode()
        pinned = httpx.Request(
            request.method, target.copy_with(host=addresses[0]), headers=headers, stream=request.stream,
            extensions={**request.extensions, "sni_hostname": target.raw_host.decode().strip("[]")},
        )
        return await self.transport.handle_async_request(pinned)

    async def aclose(self) -> None:
        await self.transport.aclose()


def public_http_options(enabled: bool) -> dict:
    return {"transport": PublicHttpsTransport(), "trust_env": False} if enabled else {}
