import { expect, test } from "@playwright/test";

test("connected workflow exposes stages, limits and lossless outputs", async ({page}) => {
  await page.route("**/api/v1/workflows/models", route => route.fulfill({json:{models:[
    {id:"model-a",provider:"free-provider",provider_model_id:"fixture-worker",tier:"small",enabled:true,synthetic:false}
  ]}}));
  const finished={request_id:"fixture-run",status:"completed",prompt:"task",
    nodes:[{key:"a",title:"First subtask",task:"Compute first",depends_on:[],tier:"small"},
      {key:"b",title:"Combine facts",task:"Preserve the first answer",depends_on:["a"],tier:"medium"}],
    attempts:[{node:"a",version:1,model_id:"model-a",provider_model:"fixture-worker",state:"accepted",verification:"step_verified_structure_only"}],
    outputs:{a:{text:"First answer ABC123",title:"First subtask",model_id:"model-a",artifact_id:"hash-a"}},
    answer:"First answer ABC123\nCombined answer retains ABC123",stop_reason:"all_steps_structurally_accepted",
    budget:{model_calls:3,consumed_tokens:90,usage_status:"known"}};
  await page.route("**/api/v1/workflows",async route => {
    const body=route.request().postDataJSON();expect(body.max_cost_usd).toBe("0");expect(body.max_model_calls).toBe(8);
    expect(body.authorize_live).toBe(true);
    await route.fulfill({json:{...finished,status:"planning",nodes:[],attempts:[],outputs:{},answer:null}});
  });
  await page.route("**/api/v1/workflows/fixture-run",route=>route.fulfill({json:finished}));
  await page.goto("/workflow");
  await expect(page.getByText("The trained tier router is not active.",{exact:false})).toBeVisible();
  const run=page.getByRole("button",{name:"Run connected workflow"});await expect(run).toBeDisabled();
  await page.getByRole("checkbox",{name:"Run on my confirmed free quotas within these limits"}).check();
  await run.click();
  await expect(page.getByRole("heading",{name:"Combined full results"})).toBeVisible();
  await expect(page.getByText("Depends on: a",{exact:false})).toBeVisible();
  await page.getByText("Preserved step output",{exact:true}).click();
  await expect(page.getByRole("region",{name:"Workflow progress"}).getByText("First answer ABC123",{exact:true})).toBeVisible();
  await page.screenshot({path:"../../artifacts/live-workflow-ui-desktop.png",fullPage:true});
  await page.setViewportSize({width:390,height:844});
  expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
  await page.screenshot({path:"../../artifacts/live-workflow-ui-mobile.png",fullPage:true});
});

test("no attested pool leaves hosted execution disabled",async({page})=>{
  await page.route("**/api/v1/workflows/models",r=>r.fulfill({json:{models:[]}}));
  await page.goto("/workflow");
  await expect(page.getByText("No attested free-quota models are available.",{exact:false})).toBeVisible();
  await expect(page.getByRole("button",{name:"Run connected workflow"})).toBeDisabled();
});
