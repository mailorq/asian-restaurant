import assert from "node:assert/strict";
import { register } from "node:module";
import test, { beforeEach } from "node:test";

register("./resolve-js.mjs", import.meta.url);

const { ask } = await import("../.test-build/api/assistant.js");
const { useAuth } = await import("../.test-build/stores/auth.js");

const user = (id) => ({ id, login: `u${id}`, phone: null, name: "", is_employee: true, is_superuser: false, staff_role: null });
const json = (status, body) =>
  new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const question = (mode = "customer") => ({ mode, conversationId: "c", messageId: "m", text: "вопрос" });

let issued = 0;
let answer = () => json(200, { answer: "да" });
const chats = [];
globalThis.document = { cookie: "csrftoken=t" };
globalThis.fetch = async (url, init = {}) => {
  if (url === "/api/assistant/token") {
    issued += 1;
    const orders_token = JSON.parse(init.body).mode === "customer" ? `o${issued}` : null;
    return json(200, { token: `t${issued}`, orders_token, expires_in: 300 });
  }
  assert.equal(url, "/assistant-api/chat");
  const headers = new Headers(init.headers);
  chats.push({ token: headers.get("Authorization"), orders: headers.get("X-Orders-Token"), credentials: init.credentials, body: JSON.parse(init.body) });
  return answer(chats.length);
};

let account = 100;
beforeEach(() => {
  // every test is another account, so no token is left from the one before
  account += 1;
  useAuth.getState().setUser(user(account));
  chats.length = 0;
  issued = 0;
  answer = () => json(200, { answer: "да" });
});

test("one token serves the questions of a session and the session itself is not sent", async () => {
  await ask(question());
  await ask(question());
  assert.equal(issued, 1);
  assert.deepEqual(chats.map((c) => c.credentials), ["omit", "omit"]);
});

test("another account or another mode never asks with the previous token", async () => {
  await ask(question());
  await ask(question("staff"));
  useAuth.getState().setUser(user(999));
  await ask(question("staff"));
  assert.deepEqual(chats.map((c) => c.token), ["Bearer t1", "Bearer t2", "Bearer t3"]);
});

test("the token for the cart goes with the questions of a customer alone", async () => {
  await ask(question());
  await ask(question("staff"));
  useAuth.getState().setUser(user(997));
  await ask(question());
  assert.deepEqual(chats.map((c) => c.orders), ["o1", null, "o3"]);
});

test("a refused token is renewed once and the question keeps its id", async () => {
  answer = (n) => (n === 1 ? json(401, { detail: "Unauthorized" }) : json(200, { answer: "да" }));
  await ask(question());
  assert.deepEqual(chats.map((c) => [c.token, c.body.message_id]), [["Bearer t1", "m"], ["Bearer t2", "m"]]);
  answer = () => json(401, { detail: "Unauthorized" });
  await assert.rejects(ask(question()), (e) => e.status === 401);
  assert.equal(chats.length, 4);
});

test("an answer that arrives after the account changed is dropped", async () => {
  answer = () => {
    useAuth.getState().setUser(user(998));
    return json(200, { answer: "чужое" });
  };
  await assert.rejects(ask(question()), (e) => e.status === 0);
});

test("the reason of a refusal reaches the person, a proxy page does not", async () => {
  answer = () => json(429, { code: "rate_limited", detail: "Слишком много вопросов, попробуйте позже" });
  await assert.rejects(ask(question()), /Слишком много вопросов/);
  answer = () => new Response("<html>502</html>", { status: 502, headers: { "content-type": "text/html" } });
  await assert.rejects(ask(question()), /временно недоступен/);
});
