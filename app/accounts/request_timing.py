"""Log how much of each request is spent waiting on the database.

Counts and milliseconds only: the URL name, method, status and, per connection alias, how many statements
ran and how long they took. It never logs SQL text, parameters or the request path, so nothing about a
patient can reach the log. It is added in config/settings/azure.py only while DJANGO_REQUEST_TIMING is set.
Enke might ask why measure at all: the app felt slow on Azure and this separates database round trips from
everything else (CPU time against wall time, new connections) before anything is moved or rewritten.
"""

import time
from contextlib import ExitStack
from logging import getLogger

from django.conf import settings
from django.db import connections
from django.db.backends.signals import connection_created

logger = getLogger("request_timing")


class RequestTimingMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.path.startswith(settings.STATIC_URL):
            return self.get_response(request)

        stats = {}

        def wrapper_for(alias):
            entry = stats.setdefault(alias, [0, 0.0])

            def wrapper(execute, sql, params, many, context):
                started = time.perf_counter()
                try:
                    return execute(sql, params, many, context)
                finally:
                    entry[0] += 1
                    entry[1] += time.perf_counter() - started

            return wrapper

        opened = []

        def on_connect(sender, connection, **kwargs):
            opened.append(connection.alias)

        started = time.perf_counter()
        cpu_started = time.process_time()
        connection_created.connect(on_connect, weak=False)
        try:
            with ExitStack() as stack:
                for alias in connections:
                    stack.enter_context(connections[alias].execute_wrapper(wrapper_for(alias)))
                response = self.get_response(request)
        finally:
            connection_created.disconnect(on_connect)
        total = time.perf_counter() - started
        cpu = time.process_time() - cpu_started

        used = {alias: entry for alias, entry in stats.items() if entry[0]}
        match = request.resolver_match
        logger.info(
            "timing view=%s method=%s status=%s total_ms=%d cpu_ms=%d db_ms=%d statements=%d new_connections=%d by_alias=%s",
            match.view_name if match else "none",
            request.method,
            response.status_code,
            total * 1000,
            cpu * 1000,
            sum(entry[1] for entry in used.values()) * 1000,
            sum(entry[0] for entry in used.values()),
            len(opened),
            " ".join(f"{alias}:{entry[0]}/{entry[1] * 1000:.0f}ms" for alias, entry in used.items()) or "none",
        )
        return response
