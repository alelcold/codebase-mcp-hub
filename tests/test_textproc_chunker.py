from codehub import textproc
from codehub.chunker import chunk_file, detect_language, extract_symbols
from codehub.paths import glob_match, is_secret


def test_split_identifier():
    assert textproc.split_identifier("getHTTPResponse_code2") == ["get", "http", "response", "code", "2"]
    assert textproc.split_identifier("reconnectWithBackoff") == ["reconnect", "with", "backoff"]


def test_terms_include_whole_and_parts_and_cjk_bigrams():
    t = textproc.terms("SocketClient 斷線重連")
    assert "socketclient" in t and "socket" in t and "client" in t
    assert {"斷線", "線重", "重連"} <= set(t)


def test_query_terms_drop_stopwords():
    assert textproc.query_terms("where is the reconnect logic?") == ["reconnect", "logic"]
    assert "如何" not in textproc.query_terms("如何斷線重連")


def test_fts_query_quotes_terms():
    assert textproc.fts_query('a "b" c') is None or '"' in textproc.fts_query('a "b" c')
    assert textproc.fts_query("upload s3") == '"upload" OR "s3"'


def test_detect_language():
    assert detect_language("a/b/C.cs") == "csharp"
    assert detect_language("x.tsx") == "typescript"
    assert detect_language("Dockerfile") == "docker"
    assert detect_language("logo.png") is None


def test_symbols_typescript():
    src = """export class SocketClient {
    public connect(url: string): void {
    }
    private reconnectWithBackoff(): void {
    }
}
export const createSocket = (url: string) => new SocketClient();
export function helper() {}
if (x) {
"""
    names = [(s.name, s.kind) for s in extract_symbols(src.splitlines(), "typescript")]
    assert ("SocketClient", "class") in names
    assert ("connect", "method") in names
    assert ("reconnectWithBackoff", "method") in names
    assert ("createSocket", "function") in names
    assert ("helper", "function") in names
    assert not any(n == "if" for n, _ in names)


def test_symbols_csharp_and_python():
    cs = ["public class PlayerController : MonoBehaviour", "    public void ApplyDamage(int amount)",
          "    private async Task<bool> LoadAvatarAsync(string id)"]
    names = {s.name for s in extract_symbols(cs, "csharp")}
    assert {"PlayerController", "ApplyDamage", "LoadAvatarAsync"} <= names
    py = ["def upload_to_s3(bucket):", "class RollbackManager:", "    async def rollback(self):"]
    assert {s.name for s in extract_symbols(py, "python")} == {"upload_to_s3", "RollbackManager", "rollback"}


def test_chunking_respects_symbol_boundaries_and_windows():
    body = "\n".join(f"    x{i} = {i}" for i in range(200))
    src = "def a():\n" + body + "\n\n# comment for b\ndef b():\n    return 1\n"
    chunks, symbols = chunk_file(src, "python", chunk_lines=80, overlap=10)
    assert chunks[0].start_line == 1
    assert all(c.end_line - c.start_line + 1 <= 80 for c in chunks)
    # the comment above b() stays with b
    last = chunks[-1]
    assert "# comment for b" in last.content and "def b" in last.content
    covered = set()
    for c in chunks:
        covered.update(range(c.start_line, c.end_line + 1))
    assert covered >= set(range(1, len(src.splitlines()) + 1)) - {202}


def test_globs_and_secrets():
    assert glob_match("src/a/b.ts", "*.ts")
    assert glob_match("src/a/b.ts", "src/**")
    assert glob_match("node_modules/x/y.js", "**/node_modules/**")
    assert not glob_match("src/b.ts", "lib/**")
    assert glob_match("library/x.json", "library/**")
    assert is_secret(".env") and is_secret("app/.env.production") and is_secret("certs/server.PEM")
    assert is_secret("config/secrets.json")
    assert not is_secret("src/SocketClient.ts")
