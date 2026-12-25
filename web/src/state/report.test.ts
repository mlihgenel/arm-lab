import { expect, test } from "vitest";
import { front, status } from "../test/panel";
import { report, scrub } from "./report";

const WHO = "alice"; // no whole path of a person in the code, not even a made-up one
test("the report has no home folder, user name or token", () => {
  const dirty = [
    `/Users/${WHO}/data/cup failed`, `/home/${WHO}/x`, "C:\\Users\\alice\\data", "owner alice, not malice", "hf_AbCdEfGhIjKlMnOpQrSt",
    "Authorization: Bearer abc.def-ghi", "http://127.0.0.1:8000/next#pair=S3cr3t_-x", "token=zzz999", "https://bob:pw123@host/x", "mail bob@example.org",
    "/dev/tty.usbmodem5AB0181234", "robot-of-carol.local answered", "carol-hub/pencil",
  ].join("\n");
  const clean = scrub(dirty, ["robot-of-carol.local", "carol-hub"]);
  for (const secret of ["/Users/", "/home/", "C:\\Users", "AbCdEf", "abc.def", "S3cr3t", "zzz999", "pw123", "bob@", "5AB0181234", "carol"]) expect(clean).not.toContain(secret);
  expect(clean).toContain("not malice"); // a word that only holds the name stays
  expect(clean.replace("malice", "")).not.toContain("alice");
  expect(clean).toContain("~/… failed"); // also the names of the folders in it
});
test("a name with signs of its own, and none, do no harm", () => {
  expect(scrub("a (x) b", ["(x)", "", "a"])).toBe("a … b"); // one letter is no name
});
const events = [{ id: 1, at: new Date(2026, 0, 2, 3, 4, 5), text: `Error in /Users/${WHO}/a`, error: true, count: 2 }];
test("what a helper needs is in it", () => {
  const made = report({
    status: status({ state: "ERROR", message: "alice/set cannot be written", versions: { agent: "0.9", lerobot: "0.7.1", lerobot_commit: null }, cameras: front, metrics: { tick_p99_ms: 3.21 }, host: { cpu_agent_pct: 31, disk_free_gb: 38.4 } as never }),
    found: [{ key: "a", tone: "stop", text: "It broke" }], doctor: { ok: false, failed: 1, warnings: 0, checks: [{ id: "x", status: "fail", name: "FFmpeg", detail: `/Users/${WHO}/bin`, fix: "Install it" }, { id: "y", status: "ok", name: "Python", detail: "3.12", fix: "" }] }, events, names: [],
  });
  for (const part of ["agent 0.9", "lerobot 0.7.1", "Error", "It broke", "FFmpeg", "Install it", "tick_p99_ms: 3.21", "disk_free_gb: 38.4", "front", "03:04:05", "×2"]) expect(made).toContain(part);
  expect(made).not.toContain("alice");
  expect(made).not.toContain("Python"); // only the checks that failed
});
test("a report can be made without a connection", () => {
  expect(report({ status: null, found: [], doctor: null, events: [], names: [] })).toContain("No status");
});
test("addresses, folders, serial numbers and whole secrets are taken out of free text", () => {
  const clean = scrub(["Connection to 192.168.42.77 failed", "at fe80::1c2:3dff:fe00:1 now", "dataset /mnt/private/work/cup is gone", "serial: SN123456", "serial number 5AB0-181", "camera C:\\Data\\Private\\capture",
    "ssh user@orin", 'token="two words"', "secret: 'a b c' end", `path /home/${WHO}/secret_set`, "/dev/serial/by-id/usb-1a86_USB_5AB0181234-if00"].join("\n"));
  for (const secret of ["192.168", "3dff", "/mnt", "private", "Private", "cup", "SN123456", "5AB0", "user@", "orin", "two", "words", "b c", "secret_set", "1a86"]) expect(clean).not.toContain(secret);
});
test("what helps and names nobody stays", () => {
  const useful = "03:04:05 E-STOP took 4 ms\nport /dev/ttyACM0 and /dev/video0\nhttp://127.0.0.1:8000/next answered\nserial port not found\nleft/right 3/4\n/api/config gave HTTP 500";
  expect(scrub(useful)).toBe(useful);
});
test("names with spaces, escaped quotes and short addresses are taken out too", () => {
  const clean = scrub([`file "/Users/${WHO}/Cup Project/private_dataset" is gone`, 'file "/Volumes/Work Drive/private_dataset" is gone', "file 'D:\\Lab Data\\private_dataset'", "in /opt/customer/private_dataset",
    "serial: ABCDEF", "at ::abcd:efef now", "at fe80::9 now", String.raw`token="se\"cret suffix" end`, String.raw`"password": "a\\\"b tail"`, "D:/Data/private_dataset", `C:/Users/${WHO}/private_dataset`].join("\n"));
  for (const secret of ["Cup", "Project", "Work", "Drive", "Lab", "Data", "private_dataset", "customer", "ABCDEF", "abcd", "efef", "fe80", "cret", "suffix", "tail", "alice"]) expect(clean).not.toContain(secret);
  expect(clean).toContain("is gone");
  expect(clean).toContain(" end");
  expect(clean).not.toContain("C:~");
});
test("versions, times and the system's own folders are no addresses and no names", () => {
  const useful = "versions 1.2.3.4\ndriver version 1.2.3.4\nfirmware v3.10.0.1\n03:04:05 done\nstd::abs failed\nlistening on ::1\n/opt/homebrew/bin/ffmpeg\n\"/usr/lib/a b\"\nit can't open 'cup' or 'pen'";
  expect(scrub(useful)).toBe(useful);
});
test("compound credential keys, multi-part cookies, UNC paths and opposite-quote paths are scrubbed", () => {
  const creds = scrub("access_token=abc123&refresh_token=random-secret; api_key=abcXYZ; Cookie: session=first; csrftoken=second");
  for (const leak of ["abc123", "random-secret", "abcXYZ", "session=first", "csrftoken", "second"]) {
    expect(creds).not.toContain(leak);
  }
  expect(creds).toContain("access_token=…");
  expect(creds).toContain("refresh_token=…");
  expect(creds).toContain("api_key=…");
  expect(creds).toContain("Cookie: …");

  const paths = scrub('file "\\\\server\\share\\private_dataset"; file "/mnt/O\'Neil Project/private_dataset"; open \\\\nas\\lab\\secret_run');
  for (const leak of ["server", "share", "private_dataset", "O'Neil", "Neil", "Project", "nas", "secret_run"]) {
    expect(paths).not.toContain(leak);
  }
  expect(paths).toBe('file "…"; file "…"; open …');
});
test("scrub stays linear on long adversarial inputs", () => {
  const start = performance.now();
  const ugly = [
    "a_".repeat(25_000),
    "token_".repeat(8_000),
    "\"\\\\a\\\\".repeat(5_000),
    ":".repeat(30_000) + "a",
    " ".repeat(30_000) + "versions 1.2.3.4",
    "Cookie: " + "a=1; ".repeat(5_000),
  ].join("\n");
  const out = scrub(ugly);
  expect(performance.now() - start).toBeLessThan(1000);
  expect(out).toContain("versions 1.2.3.4");
  expect(out).not.toContain("a=1;");
});

test("names written together, and values on the next lines, are taken out too", () => {
  for (const said of ["accessToken=SECRETV", "apiKey: SECRETV", '{"clientSecret": "SECRET V"}', "refreshToken='SECRET'", "token:\n SECRETV", 'password = "multi\nSECRET"', "token = 'a\nSECRET'"]) {
    expect(scrub(said), said).not.toContain("SECRET");
  }
  for (const said of ["monkey=5", "turkey: 5", "keyboard = 1", "the token was refused"]) expect(scrub(said)).toBe(said);
});
test("much empty space does not hold the page up", () => {
  for (const word of ["serial", "s/n", "token", "Bearer", "cookie:", "version", "token:", 'key="', "accessToken"]) {
    const began = performance.now();
    scrub(word + " ".repeat(20_000)); scrub(word + "\n".repeat(20_000)); scrub(`${word} `.repeat(4000));
    expect(performance.now() - began, word).toBeLessThan(300);
  }
});
test("unquoted tilde paths, acronym camelCase keys, full cookie lines and unclosed quotes behave safely", () => {
  expect(scrub("open ~/private_dir/secret_dataset failed")).toBe("open ~/… failed");
  const acronyms = scrub("APIKey=SECRET1; CSRFToken=SECRET2; SSHKey=SECRET3; proxyAuthorization=SECRET4");
  for (const leak of ["SECRET1", "SECRET2", "SECRET3", "SECRET4"]) expect(acronyms).not.toContain(leak);

  const cookies = scrub('Set-Cookie: sid=SECRET5; Expires=Wed, 21 Oct 2026 07:28:00 GMT; csrf=SECRET6\nCookie: a="1 2"; csrftoken=SECRET7\n{"Cookie": "a=1; b=2", "other": "ok"}');
  for (const leak of ["SECRET5", "SECRET6", "SECRET7", "csrftoken", "Expires"]) expect(cookies).not.toContain(leak);
  expect(cookies).toContain('"other": "ok"');

  const unclosed = scrub('error: token="unclosed\nState: IDLE\nvolts: 12.1\n"ok"');
  expect(unclosed).not.toContain("unclosed");
  expect(unclosed).toContain("State: IDLE");
  expect(unclosed).toContain("volts: 12.1");

  const unclosedHeading = scrub('error: token="unclosed\n\n## Findings\n- [stop] motor hot"');
  expect(unclosedHeading).not.toContain("unclosed");
  expect(unclosedHeading).toContain("## Findings");
  expect(unclosedHeading).toContain("motor hot");
});
test("four-part versions in the report's Versions section stay readable while IPs elsewhere are scrubbed", () => {
  const made = report({
    status: status({
      state: "ERROR",
      message: "connect 10.20.30.40 failed",
      versions: { agent: "0.9", lerobot: "0.7.1.0", python: "3.12.1.0", lerobot_commit: null },
    }),
    found: [],
    doctor: null,
    events: [],
    names: [],
  });
  expect(made).toContain("lerobot 0.7.1.0");
  expect(made).toContain("python 3.12.1.0");
  expect(made).not.toContain("10.20.30.40");
});
test.each([
  'password="my SECRET".', '<a token="x SECRET">', 'token="x\nSECRET".', 'password="a SECRET', 'password="a "SECRET z"',
  'key="-----BEGIN\nDEK: 1\n\nSECRET\n-----END"', `{'Cookie': 'a="1 SECRET"; c=SECRET'}`, "cookie=a=1; b=SECRET",
])("whatever follows a quoted value, nothing of it stays: %j", (said) => {
  expect(scrub(said)).not.toContain("SECRET");
});
test("what stands beside a quoted value stays", () => {
  expect(scrub('{"token": "a b", "state": "IDLE"}')).toBe('{"token": …, "state": "IDLE"}');
});
