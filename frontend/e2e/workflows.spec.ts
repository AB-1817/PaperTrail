/**
 * The ten end-to-end workflows of PAPERTRAIL.md 14.3, in order, as one user.
 * The language model behind answers and review sections is a stand-in (see e2e/stack.py).
 */
import { readFileSync } from "node:fs";
import path from "node:path";
import { expect, test, type Page } from "@playwright/test";

interface FixturePaper {
  title: string;
  year: number;
  abstract: string;
  authors: { name: string }[];
}

const fixture: { papers: FixturePaper[] } = JSON.parse(
  readFileSync(path.join(__dirname, "../../e2e/fixtures/papers.json"), "utf-8")
);
const [first, second, third] = fixture.papers;
const email = `reader-${Date.now()}@example.org`;
const password = "correct-horse-battery-staple";
const API = process.env.E2E_API_URL!;

test.describe.configure({ mode: "serial" });

let page: Page;
let firstPaperUrl = "";

test.beforeAll(async ({ browser }) => {
  page = await browser.newPage();
});

test.afterAll(async () => {
  await page.close();
});

async function signIn(target: Page, who: string, secret: string) {
  await target.goto("/login");
  await target.locator('input[type="email"]').fill(who);
  await target.locator('input[type="password"]').fill(secret);
  await target.getByRole("button", { name: "Sign in" }).click();
  await expect(target).toHaveURL(/\/workspace/);
}

async function openPaper(title: string) {
  await page.goto(`/search?q=${encodeURIComponent(title)}`);
  await page.getByRole("link", { name: title, exact: true }).first().click();
  await expect(page.getByRole("heading", { level: 1, name: title })).toBeVisible();
}

async function saveCurrentPaper() {
  await page.getByRole("button", { name: "Save paper" }).click();
  await expect(page.getByRole("button", { name: "Remove from saved" })).toBeVisible();
}

test("1. register, sign in and stay signed in after a reload", async () => {
  await page.goto("/register");
  await page.locator('input[type="email"]').fill(email);
  await page.locator('input[type="password"]').fill(password);
  await page.getByRole("button", { name: "Register" }).click();
  await expect(page.getByText("Account created")).toBeVisible();

  await signIn(page, email, password);
  await page.reload();

  await expect(page).toHaveURL(/\/workspace/);
  await expect(page.getByRole("heading", { name: "Research Workspace" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Sign out" })).toBeVisible();
  await expect(page.getByTestId("count-Saved Papers")).toHaveText("0");
});

test("2. search results name their sources", async () => {
  await page.goto(`/search?q=${encodeURIComponent(first.title)}`);

  const results = page.getByTestId("search-result");
  await expect(results.first()).toContainText(first.title);
  await expect(results.first()).toContainText(/Source: .*(openalex|arxiv)/);
  await expect(page.getByText(/indexed papers/)).toContainText(String(fixture.papers.length));

  // The filters on the page reach the search: nothing is from 2100.
  await page.getByLabel("From year").fill("2100");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page.getByText("No papers found matching your query.")).toBeVisible();

  await page.getByLabel("From year").fill(String(first.year));
  await page.getByLabel("To year").fill(String(first.year));
  await page.getByLabel("Strategy").selectOption("bm25_only");
  await page.getByRole("button", { name: "Apply filters" }).click();
  await expect(page).toHaveURL(/strategy=bm25_only/);
  await expect(results.first()).toContainText(first.title);
});

test("3. a paper page shows its metadata", async () => {
  await openPaper(first.title);
  firstPaperUrl = page.url();

  await expect(page.getByText(first.authors[0].name).first()).toBeVisible();
  await expect(page.getByText(String(first.year)).first()).toBeVisible();
  await expect(page.getByText(first.abstract.slice(0, 60))).toBeVisible();
  await expect(page.getByRole("heading", { name: /References \(\d+\)/ })).toBeVisible();
});

test("4. a saved paper is still saved after a reload", async () => {
  await saveCurrentPaper();
  await page.reload();

  await expect(page.getByRole("button", { name: "Remove from saved" })).toBeVisible();
});

test("5. add a paper to a new collection, then remove it", async () => {
  await page.getByLabel("New collection name").fill("Core reading");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByRole("checkbox", { name: "Core reading" })).toBeChecked();

  await page.goto("/workspace");
  await page.getByRole("tab", { name: "collections" }).click();
  await page.getByRole("button", { name: "Core reading (1)" }).click();
  const collection = page.getByTestId("collection");
  await expect(collection.getByRole("link", { name: first.title })).toBeVisible();

  await collection.getByRole("button", { name: "Remove from collection" }).click();
  await expect(collection.getByText("No papers in this collection.")).toBeVisible();
});

test("6. a note persists and can be edited", async () => {
  await page.goto(firstPaperUrl);
  await page.getByLabel("New note").fill("Check the evaluation setup.");
  await page.getByRole("button", { name: "Add note" }).click();
  await expect(page.getByTestId("note")).toContainText("Check the evaluation setup.");
  await page.reload();
  await expect(page.getByTestId("note")).toContainText("Check the evaluation setup.");

  await page.getByRole("button", { name: "Edit note" }).click();
  await page.getByLabel("Edit note text").fill("Evaluation setup checked.");
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByTestId("note")).toContainText("Evaluation setup checked.");
  await page.reload();
  await expect(page.getByTestId("note")).toContainText("Evaluation setup checked.");
});

test("7. recommendations explain themselves with real numbers", async () => {
  for (const paper of [second, third]) {
    await openPaper(paper.title);
    await saveCurrentPaper();
  }

  await page.goto("/recommendations");

  const item = page.getByTestId("recommendation").first();
  await expect(item).toBeVisible();
  const reasons = item.getByTestId("explanation").getByRole("listitem");
  await expect(reasons.first()).not.toBeEmpty();
  await expect(item.getByTestId("explanation")).toContainText(
    /Semantic similarity \d\.\d\d to the papers you saved/
  );
  // Exact: another sample paper's title contains this one.
  await expect(page.getByRole("link", { name: first.title, exact: true })).toHaveCount(0);
});

test("8. a review section shows checked claims and their evidence", async () => {
  await page.goto("/reviews");
  await page.getByLabel("Project title").fill("Browser test review");
  await page.getByRole("button", { name: "Create project" }).click();
  await page.getByRole("link", { name: /Browser test review/ }).click();

  await page.getByRole("tab", { name: /Papers/ }).click();
  for (const [count, paper] of [first, second].entries()) {
    await page.getByLabel("Add one of your saved papers").selectOption({ label: paper.title });
    await expect(page.getByRole("tab", { name: `Papers (${count + 1})` })).toBeVisible();
  }

  await page.getByRole("tab", { name: "sections" }).click();
  await page.getByRole("button", { name: "Generate overview" }).click();
  const section = page.getByTestId("section-overview");
  const statuses = section.getByTestId("claim-status");
  await expect(statuses.first()).toBeVisible({ timeout: 150_000 });
  await expect(statuses.filter({ hasText: /^Verified$/ }).first()).toBeVisible();
  await expect(statuses.filter({ hasText: "No citation" })).toHaveCount(1);
  await expect(section.getByText("Abstracts only")).toBeVisible();

  await section.getByRole("button", { name: "Show source 1" }).click();
  const source = section.getByRole("complementary", { name: "Source passage" });
  await expect(source).toContainText("Quoted words found");
  await expect(source).toContainText("yes");
  await expect(source).toContainText("supports");

  await page.getByRole("tab", { name: "matrix" }).click();
  await expect(page.getByRole("table")).toContainText("Not available in source");
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export Markdown" }).click();
  expect((await download).suggestedFilename()).toMatch(/literature_review_.*\.md/);
});

test("8b. a question gets an answer with a grounding badge", async () => {
  await page.goto("/rag");
  await page.getByLabel("Question", { exact: true }).fill(`What does the work "${first.title}" study?`);
  await page.getByLabel("Search in").selectOption("saved");
  await page.getByRole("button", { name: "Ask", exact: true }).click();

  await expect(page.getByTestId("grounding-badge")).toContainText(/% of claims verified/, {
    timeout: 150_000,
  });
  await expect(page.getByTestId("claim").first()).toBeVisible();
});

test("9. an experiment's metrics are computed, stored and shown", async ({ browser, request }) => {
  const token = await request.post(`${process.env.E2E_AUTH_URL}/token?grant_type=password`, {
    headers: { apikey: process.env.E2E_ANON_KEY! },
    data: { email: process.env.E2E_ADMIN_EMAIL, password: process.env.E2E_ADMIN_PASSWORD },
  });
  expect(token.ok()).toBeTruthy();
  const headers = { Authorization: `Bearer ${(await token.json()).access_token}` };
  const found = await request.post(`${API}/api/v1/search`, {
    data: { q: first.title, strategy: "bm25_only" },
  });
  const paperId = (await found.json()).data[0].id;

  const post = async (url: string, data?: object) => {
    const response = await request.post(`${API}/api/v1/evaluation${url}`, { headers, data });
    expect(response.ok(), `${url}: ${response.status()}`).toBeTruthy();
    return (await response.json()).data;
  };
  const dataset = await post("/datasets", { name: "browser-test", version: "1" });
  await post(`/datasets/${dataset.id}/judgments`, {
    query: first.title,
    paper_id: paperId,
    relevance: 2,
    annotator: "browser test",
  });
  const experiment = await post("/experiments", {
    name: "Browser test BM25",
    strategy: "bm25_only",
    dataset_id: dataset.id,
  });
  await post(`/experiments/${experiment.id}/run`);
  await post("/experiments", { name: "Never run", strategy: "bm25_only", dataset_id: dataset.id });
  await expect
    .poll(async () => {
      const results = await request.get(
        `${API}/api/v1/evaluation/experiments/${experiment.id}/results`,
        { headers }
      );
      return (await results.json()).data?.length ?? 0;
    })
    .toBeGreaterThan(0);

  const admin = await browser.newPage();
  await signIn(admin, process.env.E2E_ADMIN_EMAIL!, process.env.E2E_ADMIN_PASSWORD!);
  await admin.goto("/evaluation");
  await admin.getByRole("button", { name: /Browser test BM25/ }).click();
  // The only judged paper is the exact-title match, so it ranks first.
  await expect(admin.getByRole("row", { name: "mrr 1" })).toBeVisible();
  await expect(admin.getByRole("row", { name: /latency_ms_p50 \d/ })).toBeVisible();

  // An experiment without results says so instead of showing numbers.
  await admin.getByRole("button", { name: /Never run/ }).click();
  await expect(admin.getByText("Pending: this experiment has no results.")).toBeVisible();
  await expect(admin.getByRole("table")).toHaveCount(0);
  await admin.close();
});

test("10. after signing out, protected pages redirect to sign-in", async () => {
  await page.goto("/workspace");
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("link", { name: "Sign in" })).toBeVisible();

  for (const route of ["/workspace", "/recommendations", "/reviews", "/evaluation", "/rag"]) {
    await page.goto(route);
    await expect(page).toHaveURL(new RegExp(`/login\\?next=${encodeURIComponent(route)}`));
  }

  // The papers saved earlier are still there after signing in again.
  await signIn(page, email, password);
  await expect(page.getByTestId("count-Saved Papers")).toHaveText("3");
});
