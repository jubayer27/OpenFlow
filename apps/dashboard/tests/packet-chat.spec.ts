import {expect,test} from "@playwright/test";

const model={id:"worker",provider:"fixture",provider_model_id:"NVIDIA test worker",tier:"small",enabled:true,synthetic:false};
const planner={node:"planner",version:1,model_id:"worker",provider_model:"Planner",state:"received"};
const task={key:"a",title:"Calculate the total",task:"Use all input values",depends_on:[],tier:"small"};

test("compound Chat animates connected packets and retains full output",async({page})=>{
 let current:Record<string,unknown>={request_id:"packet-run",status:"executing",prompt:"Keep every value",nodes:[task],attempts:[planner,{node:"a",version:1,model_id:"worker",provider_model:"NVIDIA test worker",state:"running"}],outputs:{},answer:null,budget:{model_calls:2,consumed_tokens:20,usage_status:"known"}};
 await page.route("**/api/v1/workflows/models",r=>r.fulfill({json:{models:[model]}}));
 await page.route("**/api/v1/workflows",r=>r.fulfill({json:current}));
 await page.route("**/api/v1/workflows/packet-run",r=>r.fulfill({json:current}));
 await page.goto("/chat");
 await page.getByRole("combobox",{name:"Chat experience"}).selectOption("compound");
 await page.getByRole("checkbox",{name:"Run on my confirmed free quotas within these limits"}).check();
 await page.getByRole("button",{name:"Run connected workflow"}).click();
 const canvas=page.getByRole("region",{name:"Packet execution canvas"});
 await expect(canvas.locator('[data-packet="model-a"]')).toContainText("NVIDIA test worker");
 await expect(canvas.locator('.packet-edge.active')).not.toHaveCount(0);
 await canvas.getByRole("button",{name:"Pause motion",exact:true}).click();
 await expect(canvas.locator('.packet-traveler').first()).toBeHidden();
 await canvas.getByRole("button",{name:"Resume motion",exact:true}).click();
 await page.emulateMedia({reducedMotion:"reduce"});
 await expect(canvas.locator('.packet-traveler').first()).toBeHidden();
 await page.emulateMedia({reducedMotion:"no-preference"});
 await canvas.getByRole("button",{name:"Expand canvas",exact:true}).click();
 await expect(canvas).toHaveClass(/packet-expanded/);
 await canvas.getByRole("button",{name:"Fit packet view"}).click();
 await page.screenshot({path:"../../artifacts/chat-packet-active.png",animations:"disabled"});
 await page.keyboard.press("Escape");
 current={...current,status:"completed",answer:"Full total 46; discount 4.60; due 41.40",outputs:{a:{text:"Every original value KEEP-ALL-789, subtotal46.",title:task.title,model_id:"worker",artifact_id:"artifact-original"}},attempts:[planner,{node:"a",version:1,model_id:"worker",provider_model:"NVIDIA test worker",state:"accepted"}]};
 await expect(canvas.locator('[data-packet="output"]')).toHaveAttribute("data-state","done");
 await expect(canvas.locator('.packet-edge.active')).toHaveCount(0);
 await canvas.locator('[data-packet="result-a"]').click();
 await expect(canvas.getByRole("region",{name:"Selected packet"})).toContainText("KEEP-ALL-789");
 await canvas.getByRole("button",{name:"Fit packet view"}).click();
 await page.screenshot({path:"../../artifacts/chat-packet-completed.png",fullPage:true,animations:"disabled"});
 await page.setViewportSize({width:390,height:844});
 await expect.poll(()=>page.locator('.sidebar').evaluate(el=>el.getBoundingClientRect().right)).toBeLessThanOrEqual(1);
 expect(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth)).toBe(true);
 await page.screenshot({path:"../../artifacts/chat-packet-mobile.png",fullPage:true,animations:"disabled"});
});

test("standard Chat packet view labels mock traffic and supports explicit replay",async({page})=>{
 await page.goto('/chat');
 await page.getByRole('button',{name:'New conversation',exact:true}).click();
 await page.getByRole('textbox',{name:'Message',exact:true}).fill('A test conversation message');
 await page.getByRole('button',{name:'Send message',exact:true}).click();
 await page.getByText('How this was routed',{exact:true}).click();
 const canvas=page.getByRole('region',{name:'Packet execution canvas'}).first();
 await expect(canvas.getByText('Demo · synthetic events',{exact:true})).toBeVisible();
 await expect(canvas.getByText('Synthetic demo events; no hosted model ran',{exact:false})).toBeVisible();
 await expect(canvas.locator('[data-packet="output"]')).toHaveAttribute('data-state','done');
 await canvas.getByRole('button',{name:'Replay saved trace'}).click();
 await expect(canvas.getByText('Replay · synthetic events',{exact:true})).toBeVisible();
});
