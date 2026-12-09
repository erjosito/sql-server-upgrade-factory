"""Local-only, read-only application for the existing FactoryUpgradeDemo fixture."""
import hashlib
import logging
import os
import re
from contextlib import closing
from pathlib import Path

from flask import Flask, jsonify, render_template_string, request
from werkzeug.exceptions import HTTPException

APP_ID = "factory-orders-example-v1"
DATABASE = "FactoryUpgradeDemo"
SOURCE_SHA256 = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
PAGE = """<!doctype html><html lang="en"><title>Orders upgrade example</title>
<h1>Read-only Orders example</h1><p>No records are created, updated or deleted.</p>
<form><label>Minimum amount <input name="minAmount" type="number" min="0" value="{{ minimum }}"></label>
<label>After order ID <input name="afterId" type="number" min="0" value="{{ after }}"></label>
<button>Read orders</button></form>
<p>Amounts are integer fixture values, not an asserted currency or business definition.</p>
<table><tr><th>Order ID</th><th>Amount</th></tr>{% for row in orders %}
<tr><td><a href="/api/orders/{{ row.orderId }}">{{ row.orderId }}</a></td><td>{{ row.amount }}</td></tr>
{% endfor %}</table><p><a href="/api/summary">Summary JSON</a> | <a href="/api/identity">Application identity</a></p>
</html>"""


class DatabaseUnavailable(RuntimeError):
    pass


class SqlOrders:
    def rows(self, sql, parameters=()):
        connection_string = os.getenv("ORDERS_SQL_CONNECTION_STRING")
        if not connection_string:
            raise DatabaseUnavailable("Configure ORDERS_SQL_CONNECTION_STRING for a SELECT-only application identity.")
        try:
            import pyodbc
        except ImportError as error:
            raise DatabaseUnavailable("Install the Orders example requirements and Microsoft ODBC Driver 18.") from error
        try:
            with closing(pyodbc.connect(connection_string, autocommit=True, timeout=5)) as connection:
                connection.timeout = 15
                with closing(connection.cursor()) as cursor:
                    cursor.execute("SELECT DB_NAME()")
                    if cursor.fetchone()[0] != DATABASE:
                        raise DatabaseUnavailable("The connection must target the existing FactoryUpgradeDemo database.")
                    cursor.execute(sql, *parameters)
                    names = [column[0] for column in cursor.description]
                    return [dict(zip(names, row)) for row in cursor.fetchall()]
        except pyodbc.Error as error:
            logging.error("Orders SQL read failed (%s); inspect connectivity and application permissions privately.",
                          type(error).__name__)
            raise DatabaseUnavailable("SQL read failed. Inspect connectivity, fixture schema and SELECT permissions.") from error

    def orders(self, minimum, after, limit):
        return self.rows("SELECT TOP (?) OrderId orderId,Amount amount FROM dbo.Orders "
                         "WHERE Amount>=? AND OrderId>? ORDER BY OrderId", (limit, minimum, after))

    def order(self, order_id):
        return self.rows("SELECT OrderId orderId,Amount amount FROM dbo.Orders WHERE OrderId=?", (order_id,))

    def summary(self):
        return self.rows("SELECT COUNT_BIG(*) orderCount,COALESCE(SUM(CONVERT(bigint,Amount)),0) totalAmount "
                         "FROM dbo.Orders WHERE OrderId>0 AND Amount>=0")[0]

    def identity(self):
        result = self.rows("SELECT DB_NAME() databaseName,CONVERT(nvarchar(128),SERVERPROPERTY('ServerName')) serverName,"
                           "COALESCE(CONVERT(nvarchar(128),SERVERPROPERTY('InstanceName')),N'MSSQLSERVER') instanceName")[0]
        return {**result, "applicationId": APP_ID, "sourceSha256": SOURCE_SHA256}


def create_app(repository=None):
    app = Flask(__name__)
    repository = repository if repository is not None else SqlOrders()

    @app.before_request
    def local_only():
        if request.host.split(":")[0] not in ("localhost", "127.0.0.1"):
            return jsonify(error="This unauthenticated example is loopback-only."), 403

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; form-action 'self'; frame-ancestors 'none'"
        return response

    def integer(value, name, minimum=0, maximum=2147483647):
        if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,10}", value) or not minimum <= int(value) <= maximum:
            raise ValueError(f"{name} must be an integer from {minimum} to {maximum}.")
        return int(value)

    def parameters():
        allowed = {"minAmount", "afterId", "limit"}
        if set(request.args) - allowed or any(len(request.args.getlist(key)) != 1 for key in request.args):
            raise ValueError("Supply each supported query parameter at most once.")
        return (integer(request.args.get("minAmount", "0"), "minAmount"),
                integer(request.args.get("afterId", "0"), "afterId"),
                integer(request.args.get("limit", "20"), "limit", 1, 100))

    @app.get("/")
    def index():
        minimum, after, limit = parameters()
        return render_template_string(PAGE, minimum=minimum, after=after, orders=repository.orders(minimum, after, limit))

    @app.get("/api/orders")
    def orders():
        return jsonify(orders=repository.orders(*parameters()))

    @app.get("/api/orders/<order_id>")
    def order(order_id):
        rows = repository.order(integer(order_id, "orderId", 1))
        return jsonify(rows[0]) if rows else (jsonify(error="Order not found."), 404)

    @app.get("/api/summary")
    def summary():
        return jsonify(repository.summary())

    @app.get("/api/identity")
    def identity():
        return jsonify(repository.identity())

    @app.errorhandler(ValueError)
    def invalid(error):
        return jsonify(error=str(error)), 400

    @app.errorhandler(DatabaseUnavailable)
    def unavailable(error):
        return jsonify(error=str(error)), 503

    @app.errorhandler(Exception)
    def unexpected(error):
        if isinstance(error, HTTPException):
            return jsonify(error=error.description), error.code
        logging.exception("Orders request failed")
        return jsonify(error="Application error. Inspect private application logs."), 500

    return app


if __name__ == "__main__":
    create_app().run(host="127.0.0.1", port=8090, threaded=True)
