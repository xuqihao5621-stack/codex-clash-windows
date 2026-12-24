// Codex + Clash Verge Rev | Windows
function main(config, profileName) {
  return configureCodexProxy(config);
}

// For manual integration, copy from this line through the end of the file.
function configureCodexProxy(config) {
  const selectedGroup = "Proxies";
  const listener = "codex-local";
  const exists = (config["proxy-groups"] || []).some(g => g.name === selectedGroup);
  const inbound = {name: listener, type: "mixed", listen: "127.0.0.1", port: 17897, udp: false};
  config.listeners = (config.listeners || []).filter(l => l.name !== listener).concat([inbound]);
  const app = "PROCESS-PATH-REGEX,(?i)[\\\\/]OpenAI[.]Codex_[^\\\\/]+[\\\\/]app[\\\\/].*[.]exe$";
  const cli = "PROCESS-NAME-REGEX,(?i)^codex(-code-mode-host|-computer-use-swift|-windows-sandbox-service)?[.]exe$";
  const first = [];
  for (const match of ["IN-NAME," + listener, app, cli]) {
    if (exists) first.push(match + "," + selectedGroup);
    first.push(match + ",REJECT");
  }
  config.rules = first.concat((config.rules || []).filter(rule => first.indexOf(rule) < 0));
  return config;
}
