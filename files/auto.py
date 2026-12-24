"""Local-only deployment for Codex and Clash Verge Rev. Python 3.10+, PyYAML."""
import argparse
import copy
import datetime
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import re
import socket
import sys
import tempfile
import threading
from queue import Queue
import time
from urllib.parse import quote

import yaml

FILES = Path(__file__).resolve().parent
ENTRY = "codex-local"
MARK = "// codex-clash-windows: managed v2"
APP = r"PROCESS-PATH-REGEX,(?i)[\\/]OpenAI[.]Codex_[^\\/]+[\\/]app[\\/].*[.]exe$"
CLI = r"PROCESS-NAME-REGEX,(?i)^codex(-code-mode-host|-computer-use-swift|-windows-sandbox-service)?[.]exe$"
SKIP = {"direct", "reject", "reject-drop", "pass", "compatible", "global"}
PLACEHOLDER = re.compile(r"流量|到期|官网|过期|订阅|剩余|重置|traffic|expire|quota|renew", re.I)


class Stop(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Stop(message)


def read(path):
    return path.read_bytes() if path.exists() else None


def digest(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def write(path, data):
    if data is None:
        path.unlink(missing_ok=True)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        f.write(data)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def locate(explicit=None):
    if explicit:
        roots = [Path(explicit)]
    else:
        appdata = Path(os.environ["APPDATA"])
        roots = list(appdata.glob("*clash-verge*"))
        local = Path(os.environ.get("LOCALAPPDATA", appdata))
        roots += list(local.glob("*clash-verge*"))
    roots = {p.resolve() for p in roots if (p/"clash-verge.yaml").is_file()
             and (p/"profiles"/"Script.js").is_file()}
    require(len(roots) == 1, "未找到唯一的 Clash Verge Rev 配置目录。请启动客户端并加载订阅，或指定 -ClashDir。")
    return roots.pop()


def free_port(preferred, config):
    busy = {str(config.get(k)) for k in ("mixed-port", "port", "socks-port", "redir-port", "tproxy-port")}
    busy.update(str(x.get("port")) for x in config.get("listeners") or [])
    for port in ([preferred] if preferred else range(17897, 17997)):
        if str(port) in busy or not 1024 <= port <= 65535:
            continue
        with socket.socket() as sock:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port
    raise Stop("指定端口被占用、无效或默认范围不可用，请另选 -Port。")


def usable(name, proxies):
    visited = set()
    while name in proxies and name not in visited:
        visited.add(name)
        node = proxies[name]
        if (name.lower() in SKIP and name != "GLOBAL") or node.get("type", "").lower() in SKIP or PLACEHOLDER.search(name):
            return False
        if node.get("now"):
            name = node["now"]
        else:
            return not node.get("all") and bool(node.get("type"))
    return False


def choose(config, proxies, wanted=None):
    groups = [g["name"] for g in config.get("proxy-groups") or [] if isinstance(g.get("name"), str)]
    valid = [g for g in groups if not re.search(r'[,\x00-\x1f\x7f]', g) and g == g.strip()
             and g.lower() not in SKIP and g in proxies]
    if wanted:
        require(wanted in valid, "指定的策略组不存在或名称不适合分流规则。请核对组名和大小写。")
        group = wanted
    else:
        common = [g for g in valid if g.casefold() == 'proxies']
        aliases = [g for g in valid if re.fullmatch(r'[^\w]*(节点选择|代理选择|代理节点|proxy|proxy select|select proxy)', g, re.I)]
        candidates = common or aliases or valid
        require(len(candidates) == 1, "无法唯一确定策略组。请在 Clash 的代理页确认主策略组，用 -Group 指定名称。")
        group = candidates[0]
    require(usable(group, proxies), "该组指向直连、提示项或无可用出口。请在 Clash 中选择有效节点后重试。")
    return group


def environment(data, port, replace=False):
    raw = data or b""
    text = raw.decode("utf-8-sig")
    nl = "\r\n" if not text or "\r\n" in text else "\n"
    keep, no_proxy = [], ["localhost", "127.0.0.1", "::1"]
    for line in text.splitlines(keepends=True):
        match = re.match(r"^[ \t]*(?:export\s+)?(HTTP_PROXY|HTTPS_PROXY|ALL_PROXY|NO_PROXY)\s*=\s*(.*)$", line, re.I)
        if not match:
            keep.append(line)
            continue
        key, value = match[1].upper(), match[2].strip()
        if key == "NO_PROXY":
            value = value.strip('"\'')
            require(not re.search(r'[#\s$"\'\\]', value.replace(" ", "")), "NO_PROXY 格式复杂，请手动合并。")
            values = [v.strip() for v in value.split(",") if v.strip()]
            require(not any(re.search(r'[*]|(?:^|\.)(?:chatgpt|openai)\.com$', v, re.I) for v in values),
                    "NO_PROXY 含有可能跳过代理的设置，请先手动确认。")
            no_proxy.extend(values)
        else:
            require(replace, "已有代理变量。经使用者同意更换后，可加 -ReplaceProxy。")
            require(re.fullmatch(r"""['"]?(?:https?|socks5h?)://(?:127\.0\.0\.1|localhost):\d{1,5}/?['"]?""", value, re.I),
                    "已有非本地代理或复杂配置，请先手动确认，未覆盖。")
    before = "".join(keep)
    if before and not before.endswith("\n"):
        before += nl
    prefix = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    addr = f"http://127.0.0.1:{port}"
    lines = [key+"="+addr for key in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY")]
    lines.append("NO_PROXY="+",".join(dict.fromkeys(no_proxy)))
    return prefix + (before+nl.join(lines)+nl).encode("utf-8")


def script(data, group, port):
    original = data.decode("utf-8-sig")
    require(not any(s in original for s in [ENTRY, 'configureCodexProxy', 'codexOriginalMain', MARK]),
            "全局脚本已有类似配置，不能重复安装。")
    template = (FILES/"Script.js").read_text(encoding="utf-8")
    require(template.count('const selectedGroup = "Proxies";') == 1 and template.count("port: 17897") == 1,
            "脚本模板不完整，请重新下载。")
    template = template.replace('const selectedGroup = "Proxies";',
                                'const selectedGroup = '+json.dumps(group)+';').replace("port: 17897", f"port: {port}")
    if original.strip():
        pattern = r"(?m)^([ \t]*function[ \t]+)main(?=[ \t]*\()"
        require(len(re.findall(pattern, original)) == 1 and len(re.findall(r"\bmain\b", re.sub(r'(?m)^\s*//.*$', '', original))) == 1,
                "全局脚本不是单一的普通 main 函数，请先手动合并。")
        old = re.sub(pattern, r"\1codexOriginalMain", original, count=1)
        template = old.rstrip()+"\n\n"+template.replace("return configureCodexProxy(config);",
                    "return configureCodexProxy(codexOriginalMain.apply(this, arguments) || config);")
    return (MARK+"\n"+template).encode("utf-8")


def rules(group):
    return [match+","+target for match in ("IN-NAME,"+ENTRY, APP, CLI) for target in (group, "REJECT")]


def patched(config, group, port, remove=False):
    result = copy.deepcopy(config)
    prefix = rules(group)
    listener = {"name": ENTRY, "type": "mixed", "listen": "127.0.0.1", "port": port, "udp": False}
    existing = result.get("listeners") or []
    orig = result.get("rules") or []
    same = [l for l in existing if l.get("name") == ENTRY]
    if remove:
        if not same and orig[:6] != prefix:
            return result
        require(same == [listener] and orig[:6] == prefix, "已生成的规则被外部修改，请先核对。")
        result["listeners"] = [l for l in existing if l.get("name") != ENTRY]
        result["rules"] = orig[6:]
    else:
        require(not same and not any(r in orig for r in prefix), "已有同名入口或分流规则，请先检查原配置。")
        result["listeners"] = existing+[listener]
        result["rules"] = prefix+orig
    return result


class PipeClient:
    """Use only Clash Verge's local Mihomo named pipe, never an internet API."""
    def __init__(self, config):
        self.pipe = config.get("external-controller-pipe", "")
        require(re.fullmatch(r"\\\\\.\\pipe\\verge-mihomo(?:-[\w-]+)?", self.pipe, re.I),
                "只支持 Clash Verge Rev 本机命名管道控制器。未连接其他控制器。")
        self.secret = str(config.get("secret") or "")
        require(not re.search(r"[\r\n]", self.secret), "控制器配置异常。")

    def request(self, path, method="GET", data=None):
        # A stopped controller must not leave the installer blocked on a pipe.
        result = Queue()
        def send():
            try:
                result.put((True, self._request(path, method, data)))
            except Exception as exc:
                result.put((False, exc))
        worker = threading.Thread(target=send, daemon=True)
        worker.start()
        worker.join(20 if method == "PUT" else 8)
        require(not worker.is_alive(), "本机控制器响应超时，请确认 Clash 正常运行。")
        success, value = result.get_nowait()
        if not success:
            raise value
        return value

    def _request(self, path, method, data):
        body = json.dumps(data).encode() if data is not None else b""
        header = (f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n"
                  f"Authorization: Bearer {self.secret}\r\nContent-Type: application/json\r\n"
                  f"Content-Length: {len(body)}\r\n\r\n")
        with open(self.pipe, "r+b", buffering=0) as f:
            class Pipe:
                def makefile(self, *args):
                    return io.BufferedReader(f)
            raw = header.encode()+body
            require(f.write(raw) == len(raw), "向本机控制器写入不完整。")
            response = http.client.HTTPResponse(Pipe())
            response.begin()
            result = response.read()
            require(200 <= response.status < 300, f"本机控制器返回 {response.status}。")
            return json.loads(result) if result else {}

    def groups(self):
        return self.request("/proxies")["proxies"]

    def live(self, cfg):
        state = self.request("/configs")
        require(state["mode"] in ("global", "rule"), "请先在 Clash 切换到规则或全局模式。")
        for key in ("mixed-port", "socks-port", "port", "redir-port", "tproxy-port"):
            require(int(state.get(key) or 0) == int(cfg.get(key) or 0), "运行端口与生成配置不一致，请先刷新 Clash 配置。")
        require(bool((state.get('tun') or {}).get('enable')) == bool((cfg.get('tun') or {}).get('enable')),
                "TUN 状态与生成配置不一致，请先刷新 Clash 配置。")
        return state["mode"]

    def reload(self, cfg, mode, selections):
        payload = yaml.safe_dump(dict(cfg, mode=mode), allow_unicode=True, sort_keys=False, width=4096)
        self.request("/configs?force=false", "PUT", {"payload": payload})
        time.sleep(.5)
        current = self.groups()
        for k, choice in selections.items():
            if current.get(k, {}).get("now") != choice:
                require(choice in current.get(k, {}).get("all", []), "无法保留原策略组选择。")
                self.request("/proxies/"+quote(k, safe=""), "PUT", {"name": choice})
        after = self.groups()
        require(self.live(cfg) == mode and all(after.get(k, {}).get("now") == v for k, v in selections.items()),
                "运行模式或节点选择发生了变化。")

    def verify(self, port, group, mode):
        expected = "GLOBAL" if mode == "global" else group
        live_rules = self.request("/rules")["rules"]
        require([(r["payload"],r["proxy"]) for r in live_rules[:6]] ==
                [(s.split(",",1)[1].rsplit(",",1)[0], s.rsplit(",",1)[1]) for s in rules(group)],
                "运行中的规则未完整加载。")
        for attempt in range(2):
            conn = http.client.HTTPSConnection("127.0.0.1", port, timeout=9)
            conn.set_tunnel("chatgpt.com", 443)
            try:
                conn.connect()
                local = str(conn.sock.getsockname()[1])
                active = self.request("/connections").get("connections") or []
                x = next((i for i in active if str(i["metadata"].get("sourcePort")) == local
                          and str(i["metadata"].get("inboundPort")) == str(port)), None)
                require(x and expected in x["chains"] and not set(x["chains"]).intersection({"DIRECT", "REJECT"}),
                        "无法确认测试连接经过目标策略组。")
                print(f"通过：端口 {port}，{mode} 模式，已核对实时代理链和 ChatGPT TLS 证书。")
                return
            except (OSError, http.client.HTTPException):
                if attempt:
                    raise Stop("两次 TLS 连接均未成功，请检查所选策略组的节点。") from None
                time.sleep(.6)
            finally:
                conn.close()


def parse_config(data):
    # YAML 1.1 implicitly converts keys like 'on' and node labels like 'NO'.
    # Keep only lowercase true/false as booleans and leave dates as strings.
    class Reader(yaml.SafeLoader):
        pass
    Reader.yaml_implicit_resolvers = {
        k: [(tag, rx) for tag, rx in v if not tag.endswith((":bool", ":timestamp"))]
        for k, v in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }
    Reader.add_implicit_resolver("tag:yaml.org,2002:bool", re.compile(r"^(true|false)$"), list("tf"))
    return yaml.load(data, Loader=Reader)


class Deployment:
    def __init__(self, root, home, client=None):
        self.root = root
        self.home = home
        self.js = root/"profiles"/"Script.js"
        self.env = home/".env"
        self.runtime = root/"clash-verge.yaml"
        self.backups = home/"codex-clash-backups"
        self.active = self.backups/"auto-v2.json"
        self.c = read(self.runtime)
        self.cfg = parse_config(self.c)
        self.client = client or PipeClient(self.cfg)
        self.paths = (self.js, self.env)
        require(home.is_dir() and self.js.is_file(), "请确认 Codex 和 Clash 已至少启动过一次。")
        require(not any(p.is_symlink() for p in (*self.paths, self.backups, self.active)), "目标为符号链接，未自动修改。")

    def snapshot(self):
        return [read(p) for p in self.paths]

    def metadata(self):
        m = json.loads(self.active.read_bytes())
        require(re.fullmatch(r"[0-9-]{18,32}", m["id"]) and m["version"] == 2, "备份记录异常。")
        return m

    def run(self, args):
        op = args.action
        current = self.snapshot()
        managed = self.active.exists()
        if managed:
            m = self.metadata()
            require([digest(x) for x in current] == m["installed"], "安装后文件有变动，已保护现有内容。请手动对比本地备份。")
            group, port = m["group"], m["port"]
            if op in ("plan", "apply"):
                require((not args.group or args.group == group) and (not args.port or args.port == port),
                        "已有自动安装记录，切换配置前请先还原。")
                print("已有自动安装记录，未重复写入。")
                if op == "plan":
                    return
                op = "check"
        else:
            require(op in ("plan","apply"), "找不到自动部署记录。旧版手动安装请用原检查或还原入口。")
            require(not (self.backups/"active.json").exists(), "已有手动安装记录。请先用 03-还原.cmd 恢复。")
        mode = self.client.live(self.cfg)
        proxies = self.client.groups()
        if op in ("plan", "apply"):
            require(len(self.cfg.get("rules") or []) == len(self.client.request("/rules")["rules"]),
                    "运行规则与生成配置不一致，请先在 Clash 刷新配置。")
            require(all(g["name"] in proxies for g in self.cfg.get("proxy-groups") or []),
                    "策略组已切换，请先在 Clash 刷新配置。")
        selections = {k:v["now"] for k,v in proxies.items() if v.get("type") == "Selector" and v.get("now")}
        if op != "restore" and mode == "global":
            require(usable("GLOBAL",proxies), "GLOBAL 没有指向有效代理。请自行选择节点后重试。")
        if op == "check":
            self.client.verify(port, group, mode)
            return
        if op == "restore":
            dest = self.backups/m["id"]
            target = [read(dest/"Script.js"),read(dest/"codex.env")]
            require([digest(x) for x in target] == m["before"], "备份内容已变化，无法自动还原。")
            rollback_cfg = self.cfg if any(l.get("name")==ENTRY for l in self.cfg.get("listeners") or []) else patched(self.cfg,group,port)
            next_cfg = patched(self.cfg,group,port,remove=True)
        else:
            group = choose(self.cfg,proxies,args.group)
            port = free_port(args.port,self.cfg)
            target = [script(current[0],group,port), environment(current[1],port,args.replace_proxy)]
            rollback_cfg = self.cfg
            next_cfg = patched(self.cfg,group,port)
            print(f"预检通过：Clash Verge Rev，当前 {mode} 模式，专用端口 {port}，规则模式策略组 {group}。")
            if op == "plan":
                print("仅预检。没有写入配置或切换节点。")
                return
            m = dict(id=datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f"), version=2, group=group, port=port,
                     before=[digest(x) for x in current], installed=[digest(x) for x in target])
            dest = self.backups/m["id"]
            dest.mkdir(parents=True)
            for data, name in zip(current,("Script.js","codex.env")):
                if data is not None:
                    write(dest/name,data)
            write(dest/"manifest.json", json.dumps(m).encode())
        now = self.client.groups()
        require(all(now.get(k, {}).get("now") == v for k,v in selections.items()), "节点已切换，请重新预检。")
        require(self.snapshot() == current and read(self.runtime) == self.c and self.client.live(self.cfg) == mode,
                "检测到配置并发变更，已停止。")
        written = []
        reloading = False
        try:
            for i, path in enumerate(self.paths):
                require(read(path) == current[i], "配置发生并发变更。")
                write(path,target[i])
                written.append(i)
            reloading = True
            self.client.reload(next_cfg,mode,selections)
            if op == "restore":
                require(not any(x.get("payload") == ENTRY for x in self.client.request("/rules")["rules"]),
                        "还原后仍有残留规则。")
            else:
                self.client.verify(port,group,mode)
            require(self.snapshot() == target, "检测到外部修改。")
            write(self.active, None if op=="restore" else json.dumps(m).encode())
        except BaseException:
            errors = []
            for i in reversed(written):
                try:
                    require(read(self.paths[i]) == target[i], "检测到外部修改")
                    write(self.paths[i],current[i])
                except Exception:
                    errors.append(self.paths[i].name)
            if reloading:
                try:
                    self.client.reload(rollback_cfg,mode,selections)
                except Exception:
                    errors.append("Clash 内核运行状态")
            if errors:
                raise Stop("未能完全还原："+", ".join(errors)+"。请检查本地备份并重启 Clash。") from None
            print("操作未完成，已回滚本次写入。",file=sys.stderr)
            raise
        print(("已还原。" if op=="restore" else "已部署。")+"请在当前任务结束后重启 Codex。")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action",choices=["plan","apply","check","restore"])
    parser.add_argument("--clash-dir")
    parser.add_argument("--group")
    parser.add_argument("--port",type=int)
    parser.add_argument("--replace-proxy",action="store_true")
    args = parser.parse_args()
    try:
        require(sys.platform=="win32", "仅支持 Windows 和 Clash Verge Rev。")
        home = Path(os.environ.get("CODEX_HOME") or Path.home()/".codex").resolve()
        Deployment(locate(args.clash_dir),home).run(args)
    except Stop as exc:
        print("停止："+str(exc),file=sys.stderr)
        return 1
    except Exception as exc:
        # Config parse errors and networking exceptions can include private values.
        print(f"停止：{type(exc).__name__}。请核对客户端、配置格式和本机管道。未打印敏感内容。",file=sys.stderr)
        return 1
    return 0


if __name__=="__main__":
    sys.exit(main())
