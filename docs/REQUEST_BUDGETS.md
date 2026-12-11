# Retrieval and document upload limits

Search text is limited to 8,000 characters, 24,000 UTF-8 bytes and 512 distinct lexical terms. The checks apply to current, historical and routed queries over REST and MCP and run before embedding or corpus scans. Empty text is still supported for a query with an image. The multipart image query endpoint allows a 6 MiB image. The API returns a retryable HTTP 429 when a workspace or the local process reaches its search concurrency limit.

Document file uploads (Studio sync and async, and the programmatic ingest tool) permit one file up to 100 MiB. The request body can be at most 100 MiB plus 256 KiB of multipart overhead, whether or not the sender sets Content-Length. Text fields are limited to 16 KiB each. The server rejects larger bodies with HTTP 413 during reception and keeps the existing exact file-size check. Configure reverse-proxy limits and timeouts independently of these application limits.
