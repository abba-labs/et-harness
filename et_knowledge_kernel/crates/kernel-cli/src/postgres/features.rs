use super::{error, libpq::Connection, manual_rows::{Row,Rows}, parse, svd, Result};
use crate::candidate::Action;
use kernel_core::Node;
use serde_json::{json,Value};

pub(super) fn svd_row(node:&Node,group:&str,field:&svd::Field) -> Option<Row> {
    let f=node.register_feature.as_ref()?;
    let width=field.properties.get("位宽")?.parse::<u32>().ok()?;
    let offset=field.properties.get("位偏移")?.parse::<u32>().ok()?;
    let high=offset.checked_add(width.checked_sub(1)?)?;
    let range=format!("{high}:{offset}");
    if field.device!=f.device || field.peripheral!=group || field.name!=format!("{group}.{}",f.field)
        || !(f.bits==range || width==1 && f.bits==offset.to_string()) {return None;}
    Some(Row{scope:node.id.clone(),subject:f.subject(group),text:field.properties.get("字段说明")?.clone()})
}

pub(super) fn sources(db:&mut Connection,node:&Node,group:&str,rows:&Rows,version:Option<&str>) -> Result<Value> {
    let f=node.register_feature.as_ref().ok_or_else(||error("invalid_input","expected a register feature"))?;
    if !f.groups.iter().any(|g|g==group) {return Err(error("unknown_feature_group",group));}
    let action=if f.action=="read" {Action::Read} else {Action::Write};
    let operation=if action==Action::Read {"读回"} else {"写入"};
    let subject=f.subject(group);
    let mut result=Vec::new();
    let mut add=|locator:&str,row:&Row,chain:Option<Vec<String>>| {
        if let Some(entries)=row.entries(action) {
            for (value,effect) in entries {
                result.push(json!({"source_ref":locator,"fact":format!("{subject} | {operation} {value} | {effect}"),
                    "group":group,"value":value,"action":f.action,"quote":row.text,"inheritance":chain}));
            }
        }
    };
    // The PDF index identifies rows whose field name is identical to the register.
    if f.field.split_once('.').is_some_and(|(reg,field)|reg==field) {
        for (locator,row) in rows.iter().filter(|(_,r)|r.subject==subject) {add(locator,row,None);}
    }
    if let Some(v)=version {
        let locator=format!("{v}#{group}.{}",f.field);
        let field=svd::lookup(db,&locator)?;
        if field.active {
            if let Some(row)=svd_row(node,group,&field) {add(&locator,&row,Some(svd::inheritance(&locator)?));}
        }
    }
    if result.is_empty() {return Ok(json!(result));}
    parse(&db.rows("SELECT coalesce(jsonb_agg(row ORDER BY n),'[]') FROM jsonb_array_elements($1::jsonb)
        WITH ORDINALITY evidence(row,n) WHERE et_allowed(NULL,row->>'source_ref')",&[&json!(result).to_string()])?[0])
}

pub(super) fn current(db:&mut Connection,node:&Node,group:Option<&str>,after:Option<String>,
    limit:Option<u32>,query:&str) -> Result<Value> {
    let f=node.register_feature.as_ref().ok_or_else(||error("invalid_input","group query requires a register feature"))?;
    if group.is_some_and(|g|!f.groups.iter().any(|name|name==g)) {return Err(error("unknown_feature_group","group outside feature"));}
    let active=svd::active_source(db,&f.device)?;
    let rows=db.rows(include_str!("feature-current.sql"),&[&node.id,group.unwrap_or(""),&after.unwrap_or_default(),
        &limit.map(|n|n.to_string()).unwrap_or_default(),query,&active])?;
    let cards=rows.iter().map(|r|parse::<Value>(r)).collect::<Result<Vec<_>>>()?;
    Ok(json!({"node":node,"group":group,"proposals":cards}))
}
