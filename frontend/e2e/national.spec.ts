import { expect, test, type Page } from "@playwright/test";

// The national pipeline against the ARTIFICIAL long-format package (provinces 01, 06, 69; invented values).
// One serial journey: empty states -> controls -> population -> map -> cohort -> personas -> experiment -> results.
test.describe.configure({ mode: "serial" });

async function heading(page: Page, name: string | RegExp) {
  await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
}

test("sidebar groups the recorded run with experiments, and the empty dashboard reports 0 / 81 honestly", async ({ page }) => {
  await page.goto("/");
  await heading(page, "SocietyTwin Dashboard");
  const links = page.getByRole("navigation", { name: "Workbench" }).getByRole("link");
  await expect(links).toHaveText([/Dashboard/, /Population/, /Cohorts/, /Personas/, /New Experiment/, /University Sim/, /^Candidates$/, /Experiments/, /Results/, /Historical Run3/,
    /Programs/, /Candidates/, /Scenario Setup/, /Placement Results/, /Compare Scenarios/, /Validation/, /Data Sources/, /Settings/]);
  await expect(page.getByText("No experiment results yet.")).toBeVisible();
  await expect(page.locator(".tile").filter({ hasText: "Province coverage" })).toContainText("0 / 81");
  await expect(page.getByText(/supports all 81 provinces\. No official source data is loaded yet\./)).toBeVisible();
  await expect(page.getByRole("region", { name: "Pipeline status" }).getByRole("listitem").first()).toContainText("Not built");
});

test("empty states lead to building controls and generating a population", async ({ page }) => {
  await page.goto("/population");
  await expect(page.getByRole("heading", { name: "Control tables have not been built" })).toBeVisible();
  await page.getByRole("button", { name: "Build control tables" }).click();
  await expect(page.getByRole("heading", { name: "Population has not been generated" })).toBeVisible();
  await page.getByLabel("Synthetic records").fill("3000");
  await page.getByRole("button", { name: "Generate population" }).click();
  await heading(page, "Population Explorer");
  await expect(page.locator(".tile").filter({ hasText: "Synthetic records" })).toContainText("3,000");
  await expect(page.getByLabel("Population", { exact: true })).toContainText("3,000 records");
  await expect(page.getByText("3 of 81 provinces with source data")).toBeVisible();
});

test("the dashboard summarises real state and its map separates loaded from unloaded provinces", async ({ page }) => {
  await page.goto("/");
  await expect(page.locator(".tile").filter({ hasText: "Synthetic records" })).toContainText("3,000");
  await expect(page.locator(".tile").filter({ hasText: "Province coverage" })).toContainText("3 / 81");
  await expect(page.locator(".tile").filter({ hasText: "Province coverage" })).toContainText("3 of 81 provinces loaded");
  await expect(page.getByText(/Current official source data is loaded for Adana, Ankara and Bayburt only\./)).toBeVisible();
  await expect(page.getByRole("region", { name: "Pipeline status" })).toContainText("Source data loaded: 3 / 81");
  const snapshot = page.getByRole("region", { name: "Population snapshot" });
  await expect(snapshot.getByText("Age and sex")).toBeVisible();
  await expect(snapshot.getByText("Marital status")).toBeVisible();
  const map = page.getByRole("region", { name: "Türkiye province coverage" });
  await expect(map.locator("path.prov")).toHaveCount(81);
  await expect(map.locator("a[href*='province=']")).toHaveCount(3);
  await expect(map.locator("svg").getByRole("button")).toHaveCount(78);
  await expect(map.getByText(/3 with records · 0 with source data only · 78 without source data/)).toBeVisible();
  // An unloaded province explains itself (keyboard activation) instead of opening an empty explorer.
  const izmir = map.getByRole("button", { name: /İzmir/ });
  await izmir.focus();
  await page.keyboard.press("Enter");
  await expect(izmir).toHaveAttribute("aria-pressed", "true");
  await expect(map.locator(".map-tip")).toContainText("No source data loaded");
  await expect(page).not.toHaveURL(/province=/);
  await snapshot.getByRole("link", { name: /Explore population/ }).click();
  await heading(page, "Population Explorer");
});

test("the map opens a loaded province in the explorer", async ({ page }) => {
  await page.goto("/");
  const map = page.getByRole("region", { name: "Türkiye province coverage" });
  await map.locator("a[href*='province=06']").hover();
  await expect(map.locator(".map-tip")).toContainText("Synthetic records");
  await expect(map.locator(".map-tip")).toContainText("Explore population");
  await map.locator("a[href*='province=69']").click();
  await expect(page).toHaveURL(/province=69/);
  await expect(page.locator(".tile").filter({ hasText: "Provinces" })).toContainText("Bayburt");
  await expect(page.getByText("No source table is loaded for this field in the selected provinces.").first()).toBeVisible();
});

test("filters are server-side and adults-only excludes minors", async ({ page }) => {
  await page.goto("/population");
  const records = page.locator(".tile").filter({ hasText: "Synthetic records" }).locator(".tile-value");
  await expect(records).toHaveText("3,000");
  // The checkbox mirrors the URL, which updates asynchronously: click, then assert.
  await page.getByLabel("Adults only (18+)").click();
  await expect(page).toHaveURL(/adult=1/);
  await expect(page.getByLabel("Adults only (18+)")).toBeChecked();
  await expect(records).not.toHaveText("3,000");
  await page.getByRole("link", { name: "Create cohort from this selection" }).click();
  await heading(page, "Cohorts");
  await expect(page.locator(".tile").filter({ hasText: "Minors in selection" })).toContainText("0");
});

test("a cohort is saved, sampled with a seed, and its personas show visible and hidden attributes", async ({ page }) => {
  await page.goto(`/cohorts?prefill=${encodeURIComponent(JSON.stringify({ adult_only: true }))}`);
  await page.getByLabel("Cohort name").fill("e2e adults");
  await page.getByRole("button", { name: "Save cohort" }).click();
  const card = page.locator("article").filter({ hasText: "e2e adults" });
  await expect(card).toContainText("Valid");
  await card.locator("summary", { hasText: "Draw a seeded sample" }).click();
  await card.getByRole("button", { name: "Draw sample" }).click();
  await card.getByRole("link", { name: "View personas" }).first().click();
  await heading(page, "Persona Explorer");
  await expect(page.locator(".persona-card2")).toHaveCount(20);
  await expect(page.locator(".persona-card2").first()).toContainText("Adult");
  await page.getByRole("link", { name: "View 84-param profile" }).first().click();
  await expect(page.getByText("This is a fictional synthetic resident generated from aggregate statistics.")).toBeVisible();
  // The baseline record (model-visible vs hidden attributes) is in a collapsible panel since the 84-parameter profile.
  await page.locator("summary", { hasText: "Core Population Record" }).click();
  const visible = page.getByRole("region", { name: /model-visible attributes/i });
  await expect(visible).toContainText("Sex");
  await expect(page.getByText(/age: Hidden by default/)).toBeVisible();
});

test("the experiment builder compiles or loads a template and reviews a plan before confirmed stub run", async ({ page }) => {
  await page.goto("/experiments/new");
  await expect(page.getByLabel("Execution Engine:")).toHaveValue("pipeline");  // offline stub backend, relabelled "Deterministic Pipeline (No AI)"
  await page.getByRole("button", { name: /Customize Question & Templates/ }).click();
  await page.getByRole("button", { name: "Load Template" }).click();
  await expect(page.getByText(/Loaded template/)).toBeVisible();
  await expect(page.getByLabel("Policy Context / Description (shown to AI citizen personas)")).toContainText("25.20 TL");
  await page.getByRole("button", { name: "Save and review plan" }).click();
  await expect(page.locator(".tile").filter({ hasText: "Estimated calls" })).toContainText("20");
  await expect(page.locator(".tile").filter({ hasText: "Estimated cost" })).toContainText("$0");
  await expect(page.getByText(/Stub backend: deterministic placeholder/).first()).toBeVisible();
  const run = page.getByRole("button", { name: "Run experiment" });
  await expect(run).toBeDisabled();
  await page.getByRole("checkbox", { name: /I reviewed this plan/ }).check();
  await run.click();
  await expect(page).toHaveURL(/\/results\/run_/);
  await expect(page.getByText("Stub run — pipeline test only.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Response distribution (weighted)" })).toBeVisible();
  await expect(page.getByText(/valid responses from 20 personas/)).toBeVisible();
  await page.getByRole("button", { name: "Replay from cache (exact, no calls)" }).click();
  await expect(page.getByText(/replay of/)).toBeVisible();
});

test("an adult task on a cohort with minors is blocked", async ({ page }) => {
  await page.goto("/cohorts");
  await page.getByLabel("Cohort name").fill("e2e all ages");
  await page.getByRole("button", { name: "Save cohort" }).click();
  const card = page.locator("article").filter({ hasText: "e2e all ages" });
  await expect(card).toContainText("under 18");
  const cohortId = (await card.locator("dd code").first().innerText()).trim();
  await card.getByRole("link", { name: "Use in a new experiment" }).click();
  await expect(page).toHaveURL(new RegExp(`cohort=${cohortId}`));
  await page.getByRole("button", { name: /Customize Question & Templates/ }).click();
  await page.getByRole("button", { name: "Load Template" }).click();
  await page.getByRole("button", { name: "Save and review plan" }).click();
  await expect(page.getByText("Execution is blocked:")).toBeVisible();
  await expect(page.getByText("minors_in_adult_task")).toBeVisible();
  await expect(page.getByRole("button", { name: "Run experiment" })).toBeDisabled();
  const planRes = await page.request.get(`/api/v2/cohorts/${encodeURIComponent(cohortId)}`);
  expect(planRes.ok()).toBeTruthy();
});

test("validation and data sources report fit, coverage and missingness without scores", async ({ page }) => {
  await page.goto("/validation");
  await expect(page.locator(".tile").filter({ hasText: "Constraint violations" })).toContainText("0");
  await expect(page.getByText("Fit by construction (calibrated)").first()).toBeVisible();
  await expect(page.getByText(/Passing it does not show that AI personas behave like real people/)).toBeVisible();
  // Artificial Bayburt (about 30 records) cannot carry its marital margin: reported, not forced.
  await expect(page.locator(".tile").filter({ hasText: "Margins not imposed" })).toContainText("1");
  await expect(page.getByText("Calibrated in some provinces only").first()).toBeVisible();
  await expect(page.getByText(/Not imposed on the weights in 1 of 3 provinces \(Bayburt \(69\)\)/)).toBeVisible();
  await expect(page.getByRole("heading", { name: "Joint dependency & structural checks" })).toBeVisible();
  await page.goto("/data-sources");
  await expect(page.getByText("3/81 provinces").first()).toBeVisible();
  await expect(page.locator("summary").filter({ hasText: "ARTIFICIAL air passengers" })).toContainText("1/81 provinces");
  await expect(page.getByRole("heading", { name: "Remaining gaps" })).toBeVisible();
  await expect(page.getByText(/ARTIFICIAL air passengers: 1\/81 provinces; the others are STRUCTURALLY_UNAVAILABLE, not zero\./)).toBeVisible();
  await expect(page.getByText(/No province-level table supports/)).toContainText("labour_status");
  await expect(page.getByRole("heading", { name: "Package documentation compared with the data" })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Optional modules, sidecars/ })).toBeVisible();
  await expect(page.getByText(/accuracy|success rate/i)).toHaveCount(0);
  await page.goto("/settings");
  await expect(page.getByRole("heading", { name: "Constraint rules" })).toBeVisible();
});

test("pipeline-test free-text experiments and /university scenario links work end-to-end", async ({ page }) => {
  await page.goto("/experiments/new");
  await page.getByLabel("Execution Engine:").selectOption("pipeline");
  await page.getByLabel("Policy simulation prompt").fill("In your own words explain how residents in Ankara react to bus fares");
  await page.getByRole("button", { name: "Compile & review plan" }).click();
  await expect(page.getByRole("heading", { name: "Reviewed execution plan" })).toBeVisible();
  const run = page.getByRole("button", { name: "Run experiment" });
  await expect(page.getByText("Executable after confirmation")).toBeVisible();
  await page.getByRole("checkbox", { name: /I reviewed this plan/ }).check();
  await run.click();
  await expect(page).toHaveURL(/\/results\/run_/);
  await expect(page.getByRole("heading", { name: /Citizen Free-Text Responses/ })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Subgroup comparison" })).toHaveCount(0);

  await page.goto("/university?scenario=uni_tuition_hike_001");
  await expect(page.getByText(/Linked scenario:.*Ankara University Tuition/)).toBeVisible();
  await expect(page.getByRole("tab", { name: /2\. Multi-Semester Policy Dynamics/ })).toHaveAttribute("aria-selected", "true");
  await page.getByLabel("CRN Replications").fill("4");
  await page.getByLabel(/Cohort Size \(when not using/).fill("40");
  await page.getByRole("button", { name: /Run Paired CRN Simulation/ }).click();
  await expect(page.getByText(/Multi-Semester Policy Impact \(univ_/)).toBeVisible({ timeout: 15000 });
  await page.getByRole("button", { name: "Clear scenario" }).click();
  await expect(page.getByText(/Linked scenario:/)).toHaveCount(0);
});
