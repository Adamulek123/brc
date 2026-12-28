"""Retry temporary transport failures before reading a pinned response."""

import time
import urllib.error
import urllib.request


def open_pinned(url, *, timeout=60):
    for attempt in range(3):
        try:
            return urllib.request.urlopen(url, timeout=timeout)
        except TimeoutError:
            if attempt == 2:
                raise
        except urllib.error.HTTPError as error:
            error.close()
            if error.code not in (500, 502, 503, 504) or attempt == 2:
                raise
        time.sleep(2**attempt)
