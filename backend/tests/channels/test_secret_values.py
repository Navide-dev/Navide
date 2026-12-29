"""secret_values: a value that is written out is masked, and nothing else is."""

from __future__ import annotations

import pytest

from agent_team_backend.channels import redact, secret_values

R = redact.REDACTED
BODY = "Ab3xY7qLm2Zp9Wd4"
KEYS = {"plain": BODY * 2, "github": "gh" + "p_" + BODY * 2 + BODY[:4]}
#: A web token: how it is signed, what it says, and the signature.
JWT = "ey" + "JhbGciOiJIUzI1NiJ9" + ".ey" + "J" + BODY + "." + BODY * 2

#: A text with the value's place in it, ``{}``.
HIDDEN = [
    "git clone https://me:{}@h.example/x", "git clone https://{}@h.example/x", "'https://me:{}@h.example'",
    "https://h.example/cb#access_token={}&state=1", "https://h.example/cb#access_token={};run-me a", "https://h.example/cb#token={}",
]
#: What runs, or is filled in: shown as written.
SHOWN = [
    "x --token $TOKEN9", "x --token $(run-me a9)", "x --token `run-me9 a`", "x --token run-me", "x --token --now9", "x --token /x/y9", "x --token-file x9y8z7", "x --token 4096",
    "docker build --secret id=npm2,src=/x/y9 .", "docker service create --secret my_secret_v2 img", "x --secret db-password-2026 y", "x --api-key '$(run-me a9)'",
    "Bearer authentication", "the bearer token expires in 30 days", "Authorization: Bearer $TOKEN9", 'Authorization: Bearer $(run-me "a9")', "Authorization: Basic auth",
    "docker pull org/my-token:v1.2.3-build9", "docker run x/secret:2026.12.23", "token: 4096", "max_tokens: 4096", "password: str", "password: ${PW9}", "password: $(run-me a9)",
    "password: `run-me9 a`", "password: ./run2.sh", "password: /x/y9", "password: 至少8個字", "password: at least 8", "echo password: ; run-me9 a", "password:\nrun-me9 a", "token:\n  run-me9",
    "xoxb-", "eyebrow.eyelash.eyeglasses9", "secret: true", "password: ***",
    "curl -u me: h9", "curl -u me h9", "curl -u $ME:$PW h", "curl -u me:$(run-me a9) h", "curl -o u:abc123 h", "curl h; run-me -u me:abc12345", "curl h\nrun-me -u me:abc12345", "curl h | run-me -u me:abc12345",
    "python -u me:abc12345", "sudo -u me:abc12345 run-me", "curl -u me:***", "curlie -u me:abc12345", "curl -u 'me:ab c9' h",
    "mysql -u root -p db9name", "mysql -p", "mysql -p$PW db", "mysql -p$(run-me a9) db", "find /var/lib/mysql -print", "find /x/mysql -path a9", "gcc a.c -l mysql -pthread", "ssh mysql -p2222",
    "docker run --name mysql -p3306:3306 x9", "docker run --name mysql -p 3306:3306 x9", "mysql -h h; run-me -pabc12345", "cp -r mysql -pr x9", "mkdir /x/mysql -p/x/y9", "find /x/mysql -prune -o -print",
    "docker run -p 8080:80 x9", "docker run -p 127.0.0.1:8080:80 login9", "docker run x9 login -p abc12345", "docker login && docker run -p 8080:80 x9", "docker login\ndocker run -p 8080:80 x9", "ssh -p 22022 login9",
    "docker login -p $TOKEN", "docker login -p -u me9", "docker login -u me --password-stdin < /x/y9", "the docker login -p flag", "mkdir -p login9/x", "docker login -p \"$(run-me a9)\"",
    "密碼：至少 8 個字", "密碼：請看 .env9", "密碼：./x9.sh", "密碼：${PW9}", "密碼：***", "密碼是否要 abc12345", "密碼長度 12-128", "密碼: password",
    "DB_PASSWORD=$(run-me a)", 'DB_PASSWORD="$(run-me a)" b', "DB_PASSWORD=$X run-me", "DB_PASSWORD=`run-me`", "DB_PASSWORD= run-me9 a", "DB_PASSWORD=",
    "token=token", "password=settings.password", "TOKEN_FILE=/x/y9", "SSH_ASKPASS=/x/y9", "max_token=4096", "if [ $TOKEN == abc123 ]; then",
    "DB_PASSWORD='a b' run-me", "DB_PASSWORD=(run-me9 a)", "password=get_password9(x)", "alias pass=run-me9", "X=1 run-me", "monkey=abc12345", "API_KEY=<your-key>",
    "DB_PASSWORD='ab;run-me9'", "bypass=run9", "API_KEY=*** x",
    "x --password=$(run-me a)", "x --password=`run-me a`", "x --password=$HOME", 'x --password="$(run-me a)"', 'x --password="ab $X"',
    "X=--password run-me9 a", "X=1 Y=--password run-me9", ">--password run-me9", "2>--password run-me9", "X=' '--password run-me9", "X=''--password run-me9",
    "> --password run-me9", "<<< --password run-me9", "x>&  --password run-me9", "X=\\'--password run-me9", "<<<\\'--password run-me9",
    "TOKEN=run-me; $TOKEN", "TOKEN=run-me9\n$TOKEN a", "PASSWORD='run-me9'; eval $PASSWORD", "trap $PASSWORD EXIT; PASSWORD=run-me9", "export API_KEY=runme9 && $API_KEY",
    'TOKEN=run-me9; "$TOKEN"', "TOKEN=run-me9; if x; then ${TOKEN:-x}; fi", "TOKEN=run-me9; X=1 $TOKEN", "TOKEN=run-me9; ! time command $TOKEN", "TOKEN=run-me9; >/dev/null $TOKEN",
    "TOKEN=run-me9; ${!TOKEN}", "TOKEN=run-me9; sh -c '$TOKEN'", "$env:TOKEN; TOKEN=run-me9", "alias a=b pass=run-me9; pass",
    "X=密碼： run-me9 a", "X=密碼是 run-me9",
    "X=--token run-me9 a", "X=Bearer run-me9abc", "X=password: run-me9", "<<<Bearer run-me9abc", "X='a b'--token run-me9",
    "SG.", "SG.prod.example.com", "SG.a-long-region-name-22c.internal-network-host-name-with-many-parts-x", "MSG.txt", "eyJ.a.b", "eyJab.example.com",
    "x --password=ab$(run-me a)", "https://me:$(run-me)@h.example", "https://me:$TOKEN@h.example", "https://me:a;run-me@h.example",
    'echo "x --password="; run-me "a"', "bash -c 'x --password='; run-me 'a'", "https://git@github.com/a/b.git",
    "https://me:abc;run-me a@h.example/x", "x='\n--password ' ; run-me ; y=' '", "x --password 'a b'", "http://h.example:8443/a@b", "docker://h.example:5000/x@v1", "https://h.example/a:b/c@d", "x --password\nrun-me9 a",
    "the --password flag is read first", "x --password --now", "x --password <password>", "sk-learn-notes-for-2026", "sk-node-1", "task-1234567890abcdef1234", "AKIAAAA", "XAKIAQWERTY2345ASDFGH", "sk-<your-key>", "x --password=***", "x --password=…", "x --password=...",
]


@pytest.mark.parametrize("key", KEYS.values(), ids=KEYS)
@pytest.mark.parametrize("said", HIDDEN)
def test_a_written_out_value_is_masked_and_nothing_else(said: str, key: str) -> None:
    text = said.format(key)
    assert redact.redact_outgoing(text) == said.format(R)
    assert redact.redact_outgoing(said.format(R)) == said.format(R)
    assert redact.redact_outgoing(said.format("***")) == said.format("***")


#: What a value after an address's "#" may stand right against, with no space between.
AFTER = [
    "後面的說明和 a.py", "かなの文", "カナの文", "한국어 글", "，然後", "。", "！", "（見下）", "：x", "ＡＢ", "　x", "值$X", "](https://h.example/doc) 說明", "] x", "][1]",
    "😀 done", "👩‍💻", "→ next", "… and on", "— see a.py", "·x", "×2", "ข้อความ a.py", "это a.py", "هذا a.py", "él",
]
#: Keys with what an address writes in them.
WRITTEN = {**KEYS, "encoded": BODY + "%2F" + BODY + "%3D", "marks": BODY + "-" + BODY + "_" + BODY + "." + BODY, "jwt": JWT}


@pytest.mark.parametrize("key", WRITTEN.values(), ids=WRITTEN)
@pytest.mark.parametrize("after", AFTER)
def test_a_value_after_the_hash_ends_where_other_writing_begins(after: str, key: str) -> None:
    said = "看 https://h.example/cb#access_token={}" + after
    assert redact.redact_outgoing(said.format(key)) == said.format(R)
    assert redact.redact_outgoing(said.format(R)) == said.format(R)


@pytest.mark.parametrize("said", ["#token=請填入你的值", "#token=여기에", "#token=（自己填）", "#token=]x9", "#token=→next", "#token=вставьте"])
def test_a_value_after_the_hash_that_begins_with_other_writing_is_shown(said: str) -> None:
    text = "https://h.example/cb" + said
    assert redact.redact_outgoing(text) == text


@pytest.mark.parametrize("inside", ["密", "]", "é", "→"])
def test_the_cost_a_password_with_other_writing_in_it_shows_what_follows(inside: str) -> None:
    """Known and accepted, not a goal: an address writes these as %XX, so one written
    out inside a password cannot be told from the text that follows the address."""
    text = f"https://h.example/cb#password={BODY}{inside}{BODY}"
    assert redact.redact_outgoing(text) == f"https://h.example/cb#password={R}{inside}{BODY}"


@pytest.mark.parametrize("text", SHOWN)
def test_what_runs_or_is_filled_in_is_shown_as_written(text: str) -> None:
    assert redact.redact_outgoing(text) == text


@pytest.mark.parametrize("key", ["S" + "G." + BODY + "aB3-_x." + BODY * 2 + "aB3dE5fG7-_", JWT])
def test_a_key_with_dots_of_a_fixed_shape_is_masked_everywhere(key: str) -> None:
    for said in ("{}", "`{}`", "see {}, then run-me", "https://{}@h.example", "https://me:{}@h.example/x", "x\n{}\nrun-me", "Bearer {}"):
        assert redact.redact_outgoing(said.format(key)) == said.format(R)
    assert redact.redact_outgoing(f"https://{key}:x-oauth-basic@h.example") == f"https://{R}:{R}@h.example"
    assert redact.redact_outgoing(f"https://{key}:{R}@h.example") == f"https://{R}:{R}@h.example"


def test_a_token_known_by_its_shape_is_masked_though_its_variable_is_read() -> None:
    key = KEYS["github"]
    assert redact.redact_outgoing(f"GH_TOKEN={key}; $GH_TOKEN; x") == f"GH_TOKEN={R}; $GH_TOKEN; x"


def test_a_password_with_a_slash_in_an_address_is_masked_whole() -> None:
    assert redact.redact_outgoing(f"psql postgres://me:{BODY}/9+x@h.example/db") == f"psql postgres://me:{R}@h.example/db"


@pytest.mark.parametrize("name", ["", "me:", "oauth2:"])
@pytest.mark.parametrize("key", [*KEYS.values(), BODY.lower() * 2, "AK" + "IA" + "QWERTY2345ASDFGH"])
def test_a_sign_in_broken_over_lines_is_masked_where_a_line_looks_like_a_key(name: str, key: str) -> None:
    address = f"https://{name}{key}@h.example/x"
    end = address.index("@")
    for first in range(8, end + 1):
        for cuts in ([first], [first, first + 5], [first, first + 3, first + 9]):
            for gap in ("\n", "\n  ", " \u2502\n\u2502   "):
                at = [0, *(c for c in cuts if c <= end), len(address)]
                parts = [address[a:b] for a, b in zip(at, at[1:])]
                got = redact.redact_outgoing(f"cd /x && git clone {gap.join(parts)} && run-me a")
                assert got.startswith(f"cd /x && git clone https://{name[:first - 8]}") and got.endswith("@h.example/x && run-me a")
                # A short line may be a command: it is shown. A long one that is no command's name is not.
                for part, line in zip(parts[1:], got.split("\n")[1:]):
                    said = part.partition("@")[0].rpartition(":")[2]
                    assert said not in line or not secret_values._like_a_part(said), (parts, got)


def test_a_last_line_of_plain_words_is_shown_for_it_may_run() -> None:
    for last in ("ain-words", "run-me9", "x9"):
        assert redact.redact_outgoing(f"git clone https://some-pl\n{last}@h.example/x && run-me a").endswith(f"\n{last}@h.example/x && run-me a")


@pytest.mark.parametrize("between", ["run-me", "ls\n./run2.sh", "g++\nnode_a\nrun-me9"])
@pytest.mark.parametrize("last", ["a@h", "run-me@2 b", "tool@latest"])
def test_a_command_between_a_broken_address_and_an_at_sign_is_shown(between: str, last: str) -> None:
    assert redact.redact_outgoing(f": https://me:abcdefgh1234\n{between}\n{last}").endswith(f"\n{between}\n{last}")


def test_a_token_where_the_name_goes_is_masked_when_broken() -> None:
    said = f"https://{BODY}\n{BODY}:x-oauth-basic@h.example/o/r"
    assert redact.redact_outgoing(f"git clone {said} && run-me") == f"git clone https://{R}\n{R}:x-oauth-basic@h.example/o/r && run-me"
    assert redact.redact_outgoing(f"https://{BODY}:x-oauth-basic@h.example/o") == f"https://{R}:{R}@h.example/o"
    for name in (BODY + "x9", "0123456789abcdef" * 2, "s" + "k-" + BODY):
        assert redact.redact_outgoing(f"https://{name}:{R}@h.example/o") == f"https://{R}:{R}@h.example/o"
    for name in ("me%40corp2024.example", "svc-build-2024-prod", "deploy_user_01"):
        assert redact.redact_outgoing(f"https://{name}:{BODY}@h.example/o") == f"https://{name}:{R}@h.example/o"
    assert redact.redact_outgoing("https://my-long-user-name:x@h.example") == f"https://my-long-user-name:{R}@h.example"


@pytest.mark.parametrize("before", ["gh" + "p_", "AK" + "IA", "gl" + "pat-"])
@pytest.mark.parametrize("command", ["run-me", "runme", "reboot", "DEPLOY", "ls\nrun-me"])
def test_a_command_is_shown_though_it_makes_a_token_the_right_length(before: str, command: str) -> None:
    whole = {"gh": 40, "AK": 20, "gl": 26}[before[:2]]
    start = before + ((BODY * 2).upper() if before[0] == "A" else BODY * 2)[:whole - len(before) - len(command.replace("\n", ""))]
    assert redact.redact_outgoing(f": https://{start}\n{command}\n@h.example").endswith(f"\n{command}\n@h.example")


#: One line each, and every one may run.
COMMANDS = [
    "run-me", "make", "ls", "g++", "a", "./x.sh", "../b2/run2.sh", "~/bin/x9", "node_a", "run2", "installEverythingNow", "buildAllTheThings2", "MyTool2",
    "deploy-prod-v2", "deploy-prod-server-r", "x86_64-w64-mingw32-gcc", "i686-linux-gnu-g++", "aarch64-linux-gnu-gcc-13", "a1B2c3-Run.sh", "python3.11",
    "k8s", "sha256sum", "md5sha1sum", "base64decode", "installEverythingNow2Times", "SvtAv1EncApp", "GitHubCLIv2", "x86_64-apple-darwin27-clang++", "h264enc", "v2ray", "a1b2", "clang-format-18", "DEPLOY_V2", "Rscript4", "/opt/homebrew/opt/node20/bin/node", "bin/x9y8z7w6.sh", "7z", "2to3-3.11",
    "\u90e8\u7f72\u6307\u4ee4", "abcdefghijklmnopqrstuvwxyz", "ABCDEFGHIJKLMNOP", "1234567890123456", "run_all_tests_for_2026", "git-lfs", "docker-compose-v2", "sk-learn-notes", "sk_tool_name", "./x8Kq2Zp1Ab3x", "bin/x8Kq2Zp1Ab3x",
]
WITH_AT = [
    "/opt/homebrew/opt/node@20/bin/node", "node@20/bin/node", "./node@20/bin/node", "bin@prod/deploy", "a@h", "run-me@2 b", "tool@latest", "./deploy-v2.sh@prod a",
    "me@h.example", "MyTool2@h.example", "tool:v2@latest", "installEverythingNow@2", "~/x@y/z", "ssh me@h.example", "npx @scope/pkg@1", "./x@h.example/run", "x9@h.example/run", "git@github.com:a/b.git",
]
UNFINISHED = [
    "https://me:abcdefgh1234", "https://me:abcdefgh", "https://oauth2:Ab3xY7qLm2", "https://me:", "https://" + BODY, "https://h.example:8443/a1B2c3D4", "https://nas:9000",
    "https://h.example", "https://abcdefgh1234", "postgres://me:ab/cd9", "https://me", "https://me:12345",
]


@pytest.mark.parametrize("before", UNFINISHED)
def test_a_command_after_an_unfinished_address_is_never_masked(before: str) -> None:
    for last in WITH_AT:
        for box in ("\n", " \u2502\n\u2502 "):
            for between in ("", *COMMANDS, "\n".join(COMMANDS[:3]), "\n".join(COMMANDS[3:12])):
                after = box + (between.replace("\n", box) + box if between else "") + last
                got = redact.redact_outgoing(f": {before}{after}")
                assert got.endswith(after), (before, after, got)
    # The same length as the line before it is no sign of a line a terminal folded.
    same = "deploy-prod-server-" + "r" * max(1, len(": " + before) - 19)
    assert redact.redact_outgoing(f": {before}\n{same}\n{same}\nx@h").endswith(f"\n{same}\n{same}\nx@h")


@pytest.mark.parametrize("url", ["https://h.example", "https://nas", "http://nas:9000", "https://h.example/a/b", "https://h.example:8443/p", "https://me"])
@pytest.mark.parametrize("command", ["run-me@2 a", "ssh me@h.example", "./deploy-v2.sh@prod a", "npx tool@1.2.3", "tool:v2@latest a", "MyTool2@h.example"])
def test_a_command_with_an_at_sign_after_an_address_is_shown(url: str, command: str) -> None:
    for text in (f"curl {url}\n{command}", f"\u2502 curl {url} \u2502\n\u2502 {command}"):
        assert redact.redact_outgoing(text) == text


#: One of each, whole.
TOKENS = [
    KEYS["github"], "github" + "_pat_" + BODY + BODY[:6] + "_" + BODY * 3 + BODY[:11], "gl" + "pat-" + BODY + "-_x9", "gl" + "pat-" + BODY * 2 + ".01.0a1b2c3d4", JWT,
    *("gh" + kind + BODY * 2 + BODY[:4] for kind in ("o_", "u_", "s_", "r_")), "sk" + "-svcacct-" + BODY * 5, "sk" + "-admin-" + BODY * 5,
    "sk" + "-" + BODY * 3, "sk" + "-" + "0a1b2c3d" * 4, "sk" + "-proj-" + BODY + "_" + BODY * 2, "sk" + "-ant-api03-" + BODY * 5, "sk" + "-or-v1-" + "0a1b2c3d" * 8,
    "AK" + "IA" + "QWERTY2345ASDFGH", "AS" + "IA" + "QWERTY2345ASDFGH", "S" + "G." + BODY + "aB3-_x." + BODY * 2 + "aB3dE5fG7-_",
    "xox" + "b-12345678901-123456789012-" + BODY + BODY[:8], "xox" + "p-12345678901-123456789012-1234567890123-" + "0a1b2c3d" * 4, "xap" + "p-1-A0123456789-1234567890123-" + "0a1b2c3d" * 8,
    "xox" + "e.xox" + "p-1-" + BODY * 7,
]


@pytest.mark.parametrize("name", [
    "gh" + "p_" + BODY, "gh" + "o_deploy2026prod", "github" + "_pat_notes_2026_for_the_team", "gl" + "pat-" + "notes-for-the-team-1", "gl" + "pat-" + BODY, "sk" + "-" + BODY, "sk" + "-learn-" + BODY,
    "sk" + "-proj-build-2026", "sk" + "-" + BODY * 2 + "-run", "sk" + "-" + "a" * 40, "xox" + "b-notes-2026", "xox" + "b-1234567890-" + BODY, "xap" + "p-build-2026", "AK" + "IA" + BODY.upper()[:12],
    "S" + "G." + BODY + "." + BODY, "ey" + "J" + BODY + "." + BODY + "." + BODY * 2, "ey" + "J" + BODY * 2 + ".ey" + "J" + BODY + "." + BODY * 2,
])
def test_a_name_that_only_begins_like_a_token_is_shown(name: str) -> None:
    for said in ("./{} a", "{}", "git checkout {}", "x; {}.sh", "bin/{}"):
        assert redact.redact_outgoing(said.format(name)) == said.format(name)


@pytest.mark.parametrize("key", TOKENS)
def test_a_token_is_masked_wherever_it_stands(key: str) -> None:
    assert redact.redact_outgoing(f'{{"a": "{key}"}} `{key}`（{key}）') == f'{{"a": "{R}"}} `{R}`（{R}）'
    assert redact.redact_outgoing(f"echo {key}; run-me {key}") == f"echo {R}; run-me {R}"
    # The command stays, however close it stands.
    for said in ("./run-me@{}", "run-me/{}", "run-me:{}", "run-me={}", "run-me<<<{}", "run-me>{}", "'run-me'\"{}\"", "$(run-me {})", "`run-me {}`", "{};run-me", "{}|run-me", "{}&&run-me",
                 "{}\nrun-me", "{}\\\n run-me", "X={} run-me", "{{run-me,{}}}", "run-me # {}", "\u90e8\u7f72{}"):
        assert redact.redact_outgoing(said.format(key)) == said.format(R)


@pytest.mark.parametrize("key", KEYS.values(), ids=KEYS)
def test_the_older_rules_mask_what_they_did(key: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redact._filter, "_secrets", {"registered-one", "one-registered"})
    texts = [s.format(key) for s in HIDDEN] + SHOWN + [
        f'{{"password": "{key}", "note": "x"}}', f"X-Api-Key: {key};run-me", f"https://h.example/?a=1&token={key};run-me a",
        "-----BEGIN PRIVATE" + f" KEY-----\n{key}\n{key};run-me", f"/bot{key}/send token={key} {R} -k {key}",
        f'"token": "{R}{key}" --token {key} Bearer {key}', f"https://me:{key}@h.example?token={key}#x",
        "registered-one-registered registered-one", '"token": "a registered-one b" ?token=registered-one&x=1',
        f"X-Api-Key: /bot{key}/x?token=registered-one", f'"secret": "x?token={key}&b=1"',
    ]
    new = [redact.redact_outgoing(text) for text in texts]
    monkeypatch.setattr(secret_values, "RULES", ())
    old = [redact.redact_text(text) for text in texts]
    assert [redact.redact_outgoing(text) for text in texts] == old
    for now, before in zip(new, old):  # with the new rules too, all that was hidden stays so
        letters = iter(before.replace(R, ""))
        assert all(c in letters for c in now.replace(R, ""))


#: Cut short, or going on: no whole token, so only the older rules hide them.
PARTS = [t[:n] for t in TOKENS for n in (7, 12, len(t) - 1)] + [t + tail for t in TOKENS for tail in ("-run", "_x", "-", "9")]
#: Each place the older rules look at.
OLDER = [
    '{{"password": "{}", "note": "x"}}', '"token": "{}"', "'secret': '{}'", '"api_key": "{}"', "X-Api-Key: {}", "x-goog-api-key: {}; a", "https://h.example/?a=1&token={}&b=2", "https://h.example/?key={}",
    "https://h.example/bot{}/send", "-----BEGIN PRIVATE" + " KEY-----\n{}\n-----END PRIVATE" + " KEY-----", "-----BEGIN PRIVATE" + " KEY-----\n{}", "a registered-one b {}",
]


@pytest.mark.parametrize("said", OLDER)
def test_a_part_of_a_token_the_older_rules_hide_stays_hidden(said: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(redact._filter, "_secrets", {"registered-one"})
    hidden = 0
    for key in PARTS + TOKENS:
        text = said.format(key)
        before, now = redact.redact_text(text), redact.redact_outgoing(text)
        # What is left now is left in the same order before: nothing is shown that was not.
        letters = iter(before.replace(R, ""))
        assert all(c in letters for c in now.replace(R, "")), (before, now)
        hidden += before != text
    assert hidden, "the older rules hide none of these: the place says nothing"
