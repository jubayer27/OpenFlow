import { expect, test } from "@playwright/test";

const nodes = [
  {key:"a",title:"Calculate subtotal",task:"Add the item costs.",depends_on:[],tier:"small"},
  {key:"b",title:"Apply discount",task:"Use the subtotal to apply a discount.",depends_on:["a"],tier:"medium"},
];
const planner = {node:"planner",version:1,model_id:"groq-model",provider_model:"Groq planner",state:"received"};
const modelPool = {models:[{id:"groq-model",provider:"groq-fixture",provider_model_id:"Groq planner",tier:"small",enabled:true,synthetic:false},
  {id:"nv-model",provider:"nvidia-fixture",provider_model_id:"NVIDIA worker",tier:"medium",enabled:true,synthetic:false}]};
const base = {request_id:"visual-run",prompt:"Keep the full subtotal and discount.",status:"executing",nodes,
  attempts:[planner],outputs:{},answer:null,budget:{model_calls:1,consumed_tokens:50,usage_status:"known"}};
const firstOutput = {text:"1. Item costs are retained.\n2. Full subtotal is $46. TOKEN-KEEP-123",title:"Calculate subtotal",model_id:"groq-model",artifact_id:"artifact-a"};

test("live map follows planning, dispatch, repair, dependencies and preserved output", async ({page}) => {
  let current: Record<string, unknown> = {...base,status:"planning",nodes:[],attempts:[{...planner,state:"running"}]};
  await page.route("**/api/v1/workflows/models", r=>r.fulfill({json:modelPool}));
  await page.route("**/api/v1/workflows", r=>r.fulfill({json:current}));
  await page.route("**/api/v1/workflows/visual-run", r=>r.fulfill({json:current}));
  await page.goto("/workflow");
  const map = page.getByRole("region",{name:"Workflow map"});
  await expect(map.getByText("Ready when you are",{exact:true})).toBeVisible();
  await page.getByRole("checkbox",{name:"Run on my confirmed free quotas within these limits"}).check();
  await page.getByRole("button",{name:"Run connected workflow"}).click();
  await expect(map.locator('[data-stage="planner"]')).toHaveAttribute("data-state","running");
  await expect(map.getByText("Live · 1s updates",{exact:true})).toBeVisible();
  current={...base,attempts:[planner,{node:"a",version:1,model_id:"groq-model",provider_model:"Groq planner",state:"running"}]};
  await expect(map.locator('[data-node="a"]')).toHaveAttribute("data-state","running");
  await expect(map.locator('[data-node="b"]')).toHaveAttribute("data-state","waiting");
  await expect(map.locator('[data-node="b"]').getByRole("link",{name:"Calculate subtotal"})).toBeVisible();
  current={...base,attempts:[planner,{node:"a",version:1,model_id:"groq-model",provider_model:"Groq planner",state:"needs_repair",finish_reason:"length"}]};
  await expect(map.locator('[data-node="a"]')).toHaveAttribute("data-state","repairing");
  current={...base,outputs:{a:firstOutput},attempts:[planner,
    {node:"a",version:1,model_id:"groq-model",provider_model:"Groq planner",state:"needs_repair",finish_reason:"length"},
    {node:"a",version:2,model_id:"nv-model",provider_model:"NVIDIA worker",state:"accepted"},
    {node:"b",version:1,model_id:"nv-model",provider_model:"NVIDIA worker",state:"running"}]};
  await expect(map.locator('[data-node="a"]')).toHaveAttribute("data-state","completed");
  await expect(map.locator('[data-node="b"]')).toHaveAttribute("data-state","running");
  await expect(map.locator('[data-node="a"]').getByText("NVIDIA worker",{exact:true})).toBeVisible();
  await page.screenshot({path:"../../artifacts/workflow-map-running.png",fullPage:true});
  current={...current,status:"completed",answer:firstOutput.text+"\nFinal due $41.40",
    outputs:{a:firstOutput,b:{...firstOutput,text:"Final due $41.40",title:"Apply discount",artifact_id:"artifact-b"}},
    stop_reason:"all_steps_structurally_accepted"};
  await expect(map.locator('[data-stage="combine"]')).toHaveAttribute("data-state","completed");
  await expect(map.getByText("Saved run",{exact:true})).toBeVisible();
  await map.getByText("View step 1 full result",{exact:true}).click();
  await expect(map.locator('[data-node="a"] pre')).toContainText("TOKEN-KEEP-123");
  await expect(map.locator('[data-stage="output"]')).toHaveAttribute("data-state","completed");
  await page.screenshot({path:"../../artifacts/workflow-map-completed.png",fullPage:true});
  await page.setViewportSize({width:390,height:844});
  await expect.poll(() => page.locator(".sidebar").evaluate(el => el.getBoundingClientRect().right)).toBeLessThanOrEqual(1);
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:"../../artifacts/workflow-map-mobile.png",fullPage:true,animations:"disabled"});
  await map.screenshot({path:"../../artifacts/workflow-map-mobile-detail.png",animations:"disabled"});
});

test("halted and unknown usage leave later steps unexecuted and output incomplete", async ({page}) => {
  const stopped={...base,status:"halted",stop_reason:"usage_unreconciled",budget:{model_calls:2,consumed_tokens:null,usage_status:"unknown"},
    attempts:[planner,{node:"a",version:1,model_id:"groq-model",provider_model:"Groq planner",state:"usage_unknown"}]};
  await page.route("**/api/v1/workflows/models",r=>r.fulfill({json:modelPool}));
  await page.route("**/api/v1/workflows/stopped",r=>r.fulfill({json:stopped}));
  await page.goto("/workflow?run=stopped");
  const map=page.getByRole("region",{name:"Workflow map"});
  await expect(map.locator('[data-node="a"]')).toHaveAttribute("data-state","halted");
  await expect(map.locator('[data-node="b"]')).toHaveAttribute("data-state","blocked");
  await expect(map.locator('[data-stage="combine"]')).toHaveAttribute("data-state","blocked");
  await expect(map.locator('[data-stage="output"]')).toHaveAttribute("data-state","halted");
  await expect(map.getByText("Usage is unknown. Further dispatch is stopped.")).toBeVisible();
  await page.screenshot({path:"../../artifacts/workflow-map-halted.png",fullPage:true});
});

test("lost polling keeps admission disabled and shows the last known state", async({page})=>{
  await page.route("**/api/v1/workflows/models",r=>r.fulfill({json:modelPool}));
  await page.route("**/api/v1/workflows",r=>r.fulfill({json:{...base,status:"planning",nodes:[]}}));
  await page.route("**/api/v1/workflows/visual-run",r=>r.fulfill({status:502,json:{detail:"Test connection interruption"}}));
  await page.goto("/workflow");
  await page.getByRole("checkbox",{name:"Run on my confirmed free quotas within these limits"}).check();
  await page.getByRole("button",{name:"Run connected workflow"}).click();
  await expect(page.getByRole("region",{name:"Workflow map"}).getByText("Connection interrupted",{exact:true})).toBeVisible();
  await expect(page.getByRole("button",{name:"Running workflow…"})).toBeDisabled();
  await expect(page.getByText("The last saved state is shown; the server may still be working.",{exact:false})).toBeVisible();
});
