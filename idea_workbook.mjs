// Copyright (c) 2026 Sean R Fulton. All rights reserved. No permission is granted to use, copy, modify,
// or distribute this software without written permission.

// Run from idea_workbook.py with the Codex desktop spreadsheet runtime.
import fs from "node:fs/promises";
import { Workbook, SpreadsheetFile } from "@oai/artifact-tool";

const {state, edits} = JSON.parse(await fs.readFile("input.json", "utf8"));
const book = Workbook.create();
const summary = book.worksheets.add("Overview");
const sheet = book.worksheets.add("Ideas");
const navy = "#17344A", blue = "#185DA8", ink = "#1E3548", gray = "#52687B", light = "#E7EFF6";
const date = s => s && /^\d{4}-\d\d-\d\d/.test(s) ? new Date(s.slice(0,10)+"T00:00:00Z") : null;
const num = n => n === "" || n == null || !Number.isFinite(Number(n)) ? null : Number(n);
const literal = text => text?.startsWith("=") ? "'" + text : (text || null);
const fmt = (color, bold=false, size=10) => ({name:"Arial", size, bold, color});
const products = new Map();
const priority = p => ({"Sales":0, "Service":1})[p] ?? 2;
const rows = Object.entries(state.ideas).map(([id,r]) => {
  const [product,...areas] = (r.category || "Unknown").split(" - ");
  products.set(product,1);
  const [decision="Unreviewed", notes=""] = edits[id] || [];
  const before = [r.prior_status,r.prior_substatus].filter(Boolean).join(" / ");
  const after = [r.status,r.substatus].filter(Boolean).join(" / ");
  const change = before && before !== after ? before+" to "+after : null;
  return [literal(r.title),literal(product),num(r.points),null,literal(r.status),literal(decision),literal(notes),
          literal(areas.join(" - ")),literal(r.substatus),r.new ? "Yes" : null,literal(change),num(r.prior_points),
          date(r.last),date(r.posted_date),date(r.first),literal(r.snippet),null,id];
});
rows.sort((a,b)=>priority(a[1])-priority(b[1]) || (b[2]??-1)-(a[2]??-1) || a[0].localeCompare(b[0]));
const end = rows.length+4;
function layout(tab, widths, title, subtitle) {
  tab.showGridLines = false;
  widths.forEach((w,i)=>{ tab.getCell(0,i).format.columnWidth = w; });
  tab.getCell(1,0).values = [[title]];
  tab.getCell(1,0).format.font = fmt(navy,true,15);
  tab.getCell(1,0).format.rowHeight = 27;
  tab.getCell(2,0).values = [[subtitle]];
  tab.getCell(2,0).format.font = fmt(gray);
  tab.getCell(2,0).format.rowHeight = 23;
  tab.tabColor = tab===summary ? navy : blue;
}
function table(tab, headings, count, name) {
  const headers = tab.getRangeByIndexes(3,0,1,headings.length);
  headers.values = [headings];
  const t = tab.tables.add(tab.getRangeByIndexes(3,0,count+1,headings.length),true,name);
  t.style = "TableStyleLight1";
  t.showFilterButton = true;
  t.showBandedRows = true;
  headers.format = {fill:navy,font:fmt("#FFFFFF",true),rowHeight:29,
                    verticalAlignment:"center",horizontalAlignment:"center",wrapText:true};
  tab.freezePanes.freezeRows(4);
}
layout(sheet,[50,25,13,14,20,19,38,32,23,12,42,17,16,16,16,58,16,23],
       "IdeaExchange review","Filter any column. Edit Decision and Notes in the shaded cells. Save and close before refreshing.");
const area = sheet.getRange("A5:R"+end);
area.values = rows;
area.format = {font:fmt(ink),verticalAlignment:"center",rowHeight:44,wrapText:true};
table(sheet,["Idea","Product","Points","Point change","Status","Decision","Notes","Subcategory","Substatus",
  "New","Status change","Prior points","Last seen","Posted","First seen","Snippet","Link","Idea ID"],rows.length,"IdeasReview");
sheet.freezePanes.freezeColumns(1);
sheet.getRange("F5:G"+end).format.fill = "#FFF4D6";
sheet.getRange("F5:F"+end).dataValidation = {rule:{type:"list",values:["Unreviewed","Shortlist","Investigate","Pass"]}};
sheet.getRange("C5:C"+end).setNumberFormat("#,##0");
sheet.getRange("L5:L"+end).setNumberFormat("#,##0");
sheet.getRange("M5:O"+end).setNumberFormat("mmm d, yyyy");
sheet.getRange("D5:D"+end).formulas = rows.map((_,i)=>['=IF(COUNT(C'+(i+5)+',L'+(i+5)+')=2,C'+(i+5)+'-L'+(i+5)+',"")']);
sheet.getRange("D5:D"+end).setNumberFormat('+#,##0;-#,##0;0');
sheet.getRange("Q5:Q"+end).formulas = rows.map(r=>['=HYPERLINK("https://ideas.salesforce.com/s/idea/'+state.ideas[r[17]].url.split("/s/idea/")[1].match(/^[A-Za-z0-9]+/)[0]+'","View idea")']);
sheet.getRange("Q5:Q"+end).format.font = fmt(blue,true);
sheet.getRange("F5:F"+end).conditionalFormats.addCustom('=$F5="Shortlist"',{fill:"#CEEFDB",font:{color:"#075534",bold:true}});
sheet.getRange("J5:J"+end).conditionalFormats.addCustom('=$J5="Yes"',{fill:"#DEEEFF",font:{color:blue,bold:true}});
for (let i=0;i<rows.length;i++) {
  const lines = Math.max(...[0,6,10,15].map((c,k) => String(rows[i][c]||"").split("\n")
    .reduce((n,s)=>n+Math.ceil((s.length+1)/[43,32,36,50][k]),0)));
  if (lines>3) sheet.getCell(i+4,0).format.rowHeight = Math.min(400,lines*15+5);
}
for(const name of Object.keys(state.coverage)) products.set(name,1);
const names = [...products.keys()].sort((a,b)=>priority(a)-priority(b)||a.localeCompare(b));
const last = names.length+4;
layout(summary,[34,14,12,17,17,17,20,19],
  "IdeaExchange overview", (state.baseline?"Baseline":"Latest review")+"   "+state.date.slice(0,10)+
  "     "+(state.selected.length?"Browser refresh of "+state.selected.length+" categories":"Saved files only"));
const data = summary.getRange("A5:H"+last);
data.values = names.map(p=>[literal(p),null,null,null,null,null,date(state.coverage[p]?.date),state.coverage[p]?.count??null]);
data.format = {font:fmt(ink),rowHeight:26,verticalAlignment:"center"};
table(summary,["Product","Saved","New","Gained points","Status changed","Shortlisted","Last browser pull","Pulled ideas"],names.length,"ProductOverview");
summary.getRange("G5:G"+last).setNumberFormat("mmm d, yyyy");
const col = c => "Ideas!$"+c+"$5:$"+c+"$"+end;
summary.getRange("B5:F"+last).formulas = names.map((_,i)=>{
  const start = "=COUNTIFS("+col("B")+",$A"+(5+i);
  return [start+")",start+","+col("J")+', "Yes")',start+","+col("D")+', ">0")',
          start+","+col("K")+', "<>")',start+","+col("F")+', "Shortlist")'];
});
summary.getRange("B5:F"+last).setNumberFormat("#,##0");
summary.getCell(last,0).values = [["All products"]];
summary.getRange("B"+(last+1)+":F"+(last+1)).formulas = [["B","C","D","E","F"].map(c=>"=SUM("+c+"5:"+c+last+")")];
summary.getRange("A"+(last+1)+":F"+(last+1)).format = {fill:light,font:fmt(navy,true,11),rowHeight:28,numberFormat:"#,##0"};
const lines = [
  "Open Ideas to filter by product, sort by point change or mark a decision. Your notes follow the idea ID.",
  "New means first seen in this collection. Changes compare the two most recent observations of each idea.",
  "Saved includes earlier ideas outside this pull. A blank browser date means the product has only local data.",
  "Sources are the local IdeaExchange list and saved observations. Each View idea link opens the original request."
];
for (const [i,s] of lines.entries()) {
  const cell = summary.getCell(last+i+2,0);
  cell.values = [[s]];
  cell.format.font = fmt(gray);
  cell.format.rowHeight = 20;
}
book.recalculate();
const totals = summary.getRange("B"+(last+1)+":F"+(last+1)).values[0];
const expected = [rows.length,rows.filter(r=>r[9]).length,
  rows.filter(r=>r[2]!=null && r[11]!=null && r[2]>r[11]).length,rows.filter(r=>r[10]).length,
  rows.filter(r=>r[5]?.toLowerCase()==="shortlist").length];
if (expected.some((n,i)=>totals[i]!==n)) throw new Error("Overview counts "+totals+" disagree with Ideas "+expected);
if (process.env.PPF_IDEAS_PREVIEW) {
  for (const [tab,range] of [["Overview","A1:H"+(last+7)],["Ideas","A1:G11"]]) {
    const image = await book.render({sheetName:tab,range,scale:1,format:"png"});
    await fs.writeFile("../"+tab+".png",new Uint8Array(await image.arrayBuffer()));
  }
  console.log((await book.inspect({kind:"region",sheetId:"Overview",range:"A4:H"+(last+1),maxChars:1400})).ndjson);
}
await (await SpreadsheetFile.exportXlsx(book)).save("IdeaExchange.xlsx");
