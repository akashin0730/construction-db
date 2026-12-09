// 建設業DB の「AIに聞く」中継サーバー（Cloudflare Workers）。
// 検索画面（GitHub Pages）から質問と DB の該当データを受け取り、Claude に Web 検索つきで答えさせて、
// 回答を少しずつ（NDJSON で）返す。API キーはここ（Workers の Secret）にだけ置き、画面には出さない。
import Anthropic from "@anthropic-ai/sdk";

export interface Env {
  ANTHROPIC_API_KEY: string;
  ASK_PASSWORD: string;          // 画面で入れる合言葉。これを知っている人だけが使える
  ALLOWED_ORIGINS?: string;      // カンマ区切り。既定は GitHub Pages と localhost
  MODEL?: string;                // 既定 claude-opus-5-5
}

const DEFAULT_ORIGINS = ["https://akashin0730.github.io", "http://localhost:8765"];
const MAX_CONTEXT_CHARS = 60_000;

const SYSTEM = `あなたは日本の建設業界に詳しいアナリストです。利用者は建設業DB（国税庁法人番号・EDINET決算などを法人番号で結んだ公開データ）の検索窓から質問しています。

回答のしかた:
- 日本語で、結論を先に書く。見出し（##）と箇条書きで読みやすく。長さは質問に合わせ、深掘りを求められたら具体的に（取り組みの名前、時期、数字、体制、成果、課題）。
- 「DBのデータ」として渡された数字は信頼できる一次データとして優先して使う。足りない情報は web_search / web_fetch で調べる。会社の公式サイト、IR資料（統合報告書・有価証券報告書・決算説明資料）、官公庁、業界紙を優先する。
- 比較を求められたら、表（Markdown）で並べてから違いと理由を説明する。
- 推測と事実を分ける。調べても分からないことは分からないと書く。数字には時点（何年何月期か）を付ける。
- 本文中で使った情報の出典は検索結果の引用として残す（引用機能で付く）。`;

function cors(origin: string | null, env: Env): Record<string, string> {
  const allowed = (env.ALLOWED_ORIGINS?.split(",").map((s) => s.trim()) ?? DEFAULT_ORIGINS);
  const ok = origin && allowed.includes(origin);
  return {
    "Access-Control-Allow-Origin": ok ? origin : allowed[0],
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, X-Ask-Password",
    "Access-Control-Max-Age": "86400",
    Vary: "Origin",
  };
}

function safeEqual(a: string, b: string): boolean {
  if (!a || !b || a.length !== b.length) return false;
  let d = 0;
  for (let i = 0; i < a.length; i++) d |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return d === 0;
}

export default {
  async fetch(req: Request, env: Env): Promise<Response> {
    const headers = cors(req.headers.get("Origin"), env);
    if (req.method === "OPTIONS") return new Response(null, { headers });
    if (req.method !== "POST") return new Response("POST only", { status: 405, headers });
    if (!safeEqual(req.headers.get("X-Ask-Password") ?? "", env.ASK_PASSWORD ?? "")) {
      return Response.json({ error: "合言葉が違います" }, { status: 401, headers });
    }

    let body: { q?: string; context?: string };
    try {
      body = await req.json();
    } catch {
      return Response.json({ error: "JSON で送ってください" }, { status: 400, headers });
    }
    const q = (body.q ?? "").trim().slice(0, 500);
    if (!q) return Response.json({ error: "質問が空です" }, { status: 400, headers });
    let context = body.context ?? "";
    let contextNote = "";
    if (context.length > MAX_CONTEXT_CHARS) {
      context = context.slice(0, MAX_CONTEXT_CHARS);
      contextNote = "\n（DBのデータは長いため途中までです）";
    }

    const { readable, writable } = new TransformStream<Uint8Array, Uint8Array>();
    const writer = writable.getWriter();
    const enc = new TextEncoder();
    const send = (t: string, v: unknown) => writer.write(enc.encode(JSON.stringify({ t, v }) + "\n"));

    const run = async () => {
      const client = new Anthropic({ apiKey: env.ANTHROPIC_API_KEY });
      const messages: Anthropic.Beta.Messages.BetaMessageParam[] = [{
        role: "user",
        content: context
          ? `<db_data>\n${context}${contextNote}\n</db_data>\n\n質問: ${q}`
          : `質問: ${q}`,
      }];
      const sources = new Map<string, string>();
      const usage = { input_tokens: 0, output_tokens: 0, web_searches: 0 };
      try {
        for (let turn = 0; turn < 4; turn++) {
          const stream = client.beta.messages.stream({
            model: env.MODEL || "claude-opus-5-5",
            max_tokens: 16000,
            system: SYSTEM,
            output_config: { effort: "medium" },
            betas: ["server-side-fallback-2026-07-01"],
            fallbacks: "default",
            tools: [
              { type: "web_search_20260318", name: "web_search", max_uses: 6,
                user_location: { type: "approximate", country: "JP", timezone: "Asia/Tokyo" } },
              { type: "web_fetch_20260318", name: "web_fetch", max_uses: 6 },
            ],
            messages,
          });
          for await (const ev of stream) {
            if (ev.type === "content_block_start" && ev.content_block.type === "server_tool_use") {
              await send("status", ev.content_block.name === "web_search" ? "Webを検索しています…" : "ページを読んでいます…");
            } else if (ev.type === "content_block_delta") {
              if (ev.delta.type === "text_delta") await send("text", ev.delta.text);
              else if (ev.delta.type === "citations_delta") {
                const c = ev.delta.citation;
                if ("url" in c && c.url) sources.set(c.url, ("title" in c && c.title) || c.url);
              }
            }
          }
          const msg = await stream.finalMessage();
          usage.input_tokens += msg.usage.input_tokens + (msg.usage.cache_read_input_tokens ?? 0);
          usage.output_tokens += msg.usage.output_tokens;
          usage.web_searches += msg.usage.server_tool_use?.web_search_requests ?? 0;
          if (msg.stop_reason === "pause_turn") {
            messages.push({ role: "assistant", content: msg.content });
            continue;
          }
          if (msg.stop_reason === "refusal") await send("text", "\n\n（この質問には回答できませんでした）");
          break;
        }
        await send("sources", [...sources].map(([url, title]) => ({ url, title })));
        await send("done", usage);
      } catch (e) {
        const m = e instanceof Error ? e.message : String(e);
        await send("error", m);
      } finally {
        await writer.close();
      }
    };
    // 応答を返しながら裏で生成を続ける
    const ctxRun = run();
    void ctxRun;
    return new Response(readable, {
      headers: { ...headers, "Content-Type": "application/x-ndjson; charset=utf-8", "Cache-Control": "no-store" },
    });
  },
} satisfies ExportedHandler<Env>;
