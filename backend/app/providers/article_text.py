"""Extract the original body from public Eastmoney news articles."""
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


def _article_url(url: str) -> str:
    parts = urlsplit(url)
    host = parts.hostname or ""
    if (
        parts.scheme in {"http", "https"}
        and re.fullmatch(r"[a-z0-9-]+\.eastmoney\.com", host)
        and parts.netloc.lower() == host
        and re.fullmatch(r"/a/[0-9]+\.html", parts.path)
    ):
        return f"https://{host}{parts.path}"
    return ""


class _ArticleRedirects(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, new_url):
        target = _article_url(new_url)
        if target:
            return super().redirect_request(request, response, code, message, headers, target)
        return None


class _ArticleBody(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.container = ""
        self.depth = 0
        self.parts = []
        self.complete = False

    def handle_starttag(self, tag, attrs):
        if self.complete:
            return
        if self.depth:
            self.parts.append(self.get_starttag_text())
            self.depth += tag == self.container
        elif tag in {"div", "article", "section"}:
            fields = dict(attrs)
            body_names = {"contentbody", "articlebody", "article-body", "article-content", "articlecontent"}
            names = {str(fields.get("id", "")).lower(), *str(fields.get("class", "")).lower().split()}
            if body_names & names:
                self.container = tag
                self.depth = 1

    def handle_startendtag(self, tag, attrs):
        if self.depth:
            self.parts.append(self.get_starttag_text())

    def handle_endtag(self, tag):
        if self.depth:
            self.depth -= tag == self.container
            if self.depth:
                self.parts.append(f"</{tag}>")
            else:
                self.complete = True

    def handle_data(self, data):
        if self.depth:
            self.parts.append(data)

    def handle_entityref(self, name):
        self.handle_data(f"&{name};")

    def handle_charref(self, name):
        self.handle_data(f"&#{name};")


def article_body(url: str, headers: dict) -> str:
    target = _article_url(url)
    if not target:
        return ""
    request = Request(target, headers=headers)
    with build_opener(_ArticleRedirects()).open(request, timeout=8) as response:
        page = response.read(2 * 1024 * 1024).decode(response.headers.get_content_charset() or "utf-8", errors="replace")
    parser = _ArticleBody()
    parser.feed(page)
    parser.close()
    return "".join(parser.parts).strip() if parser.complete else ""
