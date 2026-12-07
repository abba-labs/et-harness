use super::{error, libpq::Connection, parse, Result};
use kernel_core::{CatalogGroup, Taxonomy};
use serde_json::{json, Value};

// The original, validated project file remains the database's bootstrap identity.
// Overlay only committed directory edits; no original fact or source key changes.
pub(super) fn refresh(db: &mut Connection, taxonomy: &mut Taxonomy, revision: &mut i64) -> Result<()> {
    let rows = db.rows("SELECT jsonb_build_array(revision,definition) FROM et_catalog_group
                       WHERE revision>$1::bigint ORDER BY revision", &[&revision.to_string()])?;
    for row in rows {
        let (next, group): (i64, CatalogGroup) = parse(&row)?;
        if next != *revision + 1 {
            return Err(error("catalog_error", "nonconsecutive catalog revisions"));
        }
        taxonomy.insert_group(group)?;
        *revision = next;
    }
    Ok(())
}

pub(super) fn insert(db: &mut Connection, taxonomy: &Taxonomy, actor: &str, cached: i64, expected: i64,
                     mut group: CatalogGroup, preview: bool) -> Result<Value> {
    group.children.sort();
    let encoded = json!(&group).to_string();
    db.transaction(|db| {
        // Serialize administrative edits only; contributions continue using their stable IDs.
        db.rows("SELECT singleton FROM et_catalog WHERE singleton FOR UPDATE", &[])?;
        let revision: i64 = parse(&db.rows("SELECT coalesce(max(revision),0) FROM et_catalog_group", &[])?[0])?;
        let previous = db.rows("SELECT revision FROM et_catalog_group WHERE group_id=$1 AND definition=$2::jsonb",
                               &[&group.id, &encoded])?;
        if let Some(saved) = previous.first() {
            return Ok(json!({"status":"already_present","revision":revision,"applied_revision":parse::<i64>(saved)?}));
        }
        if expected != revision || cached != revision {
            return Err(error("catalog_revision_conflict", format!("expected {expected}, current {revision}")));
        }
        taxonomy.validate_group(&group)?;
        if preview {
            let mut todo = group.children.clone();
            let mut affected = Vec::new();
            while let Some(id) = todo.pop() {
                todo.extend(taxonomy.children(&id).map(|n| n.id.clone()));
                affected.push(id);
            }
            let rows = db.rows("WITH affected AS (SELECT id,node FROM et_proposal
                    WHERE node IN (SELECT jsonb_array_elements_text($1::jsonb)))
                SELECT jsonb_build_object('count',(SELECT count(*) FROM affected),'examples',
                    coalesce((SELECT jsonb_agg(s ORDER BY id) FROM
                        (SELECT id,node FROM affected ORDER BY id LIMIT 20) s),'[]'::jsonb))",
                &[&json!(affected).to_string()])?;
            return Ok(json!({"status":"preview","revision":revision,"group":group,
                "affected_node_ids":affected,"proposals":parse::<Value>(&rows[0])?}));
        }
        let next = revision + 1;
        db.rows("INSERT INTO et_catalog_group(revision,definition,actor) VALUES($1::bigint,$2::jsonb,$3)",
                &[&next.to_string(), &encoded, actor])?;
        Ok(json!({"status":"inserted","revision":next,"group":group.id}))
    })
}
