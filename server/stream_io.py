"""Line framing for nonblocking subprocess pipes."""


def byte_lines(buffer, chunk):
    """Split on LF across reads and flush the final partial line at EOF."""
    start = 0
    while (end := chunk.find(b"\n", start)) != -1:
        buffer.extend(chunk[start:end + 1])
        yield bytes(buffer)
        buffer.clear()
        start = end + 1
    buffer.extend(chunk[start:])
    if not chunk and buffer:
        yield bytes(buffer)
        buffer.clear()
