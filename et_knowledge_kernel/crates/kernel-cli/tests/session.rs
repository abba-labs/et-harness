use serde_json::{json, Value};
use std::io::{BufRead, BufReader, Write};
use std::process::{Child, ChildStdout, Command, Stdio};

const TAXONOMY: &str = concat!(env!("CARGO_MANIFEST_DIR"), "/../../examples/taxonomy.json");
const DEMO: &str = include_str!("../../../examples/session.jsonl");

struct Agent {
    process: Child,
    reader: BufReader<ChildStdout>,
}

impl Agent {
    fn open() -> Self {
        let mut process = Command::new(env!("CARGO_BIN_EXE_kernel-cli"))
            .arg(TAXONOMY)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .spawn()
            .unwrap();
        let reader = BufReader::new(process.stdout.take().unwrap());
        Self { process, reader }
    }

    fn line(&mut self, line: &str) -> Value {
        let pipe = self.process.stdin.as_mut().unwrap();
        writeln!(pipe, "{line}").unwrap();
        pipe.flush().unwrap();
        let mut output = String::new();
        assert!(self.reader.read_line(&mut output).unwrap() > 0);
        serde_json::from_str(&output).unwrap()
    }

    fn ask(&mut self, value: Value) -> Value {
        self.line(&value.to_string())
    }

    fn demo(&mut self) -> Vec<Value> {
        DEMO.lines()
            .map(|line| {
                let reply = self.line(line);
                assert_eq!(reply["ok"], true, "{reply}");
                reply["result"].clone()
            })
            .collect()
    }
}

impl Drop for Agent {
    fn drop(&mut self) {
        drop(self.process.stdin.take());
        self.process.wait().unwrap();
    }
}

#[test]
fn ambiguous_source_stays_unassigned_and_scoped_context_preserves_provenance() {
    let mut agent = Agent::open();
    let results = agent.demo();
    let candidates = results[3].as_array().unwrap();
    assert_eq!(candidates.len(), 4);
    for id in [
        "a.spi0.rxwm",
        "a.uart0.rxwm",
        "b.uart0.rxwm",
        "uart-v1.rxwm",
    ] {
        assert!(candidates
            .iter()
            .any(|c| c["node"] == id && c["matched"] == json!(["RXWM"])));
    }
    assert_eq!(results[4]["observation"]["text"], "将 RXWM 写为 4。");
    assert_eq!(results[4]["proposals"], json!([]));
    assert_eq!(results[6][0]["node"], "a.uart0.rxwm");
    assert_eq!(results[7]["proposals"][0]["proposal"]["id"], "p-spec");
    let local = results[9]["proposals"].as_array().unwrap();
    assert_eq!(local.len(), 2);
    let run = local
        .iter()
        .find(|p| p["proposal"]["id"] == "p-run")
        .unwrap();
    assert_eq!(run["proposal"]["link"]["relation"], "conflicts");
    assert_eq!(run["source_ref"], "示例运行 A17 / serial.log 第 24 行");
    let shared = &results[10]["proposals"];
    assert_eq!(shared.as_array().unwrap().len(), 1);
    assert_eq!(shared[0], results[7]["proposals"][0]);
}

#[test]
fn retransmission_after_unknown_ack_is_idempotent_and_changed_ids_are_rejected() {
    let mut agent = Agent::open();
    let demo_lines: Vec<_> = DEMO.lines().collect();
    let baseline = agent.demo();
    assert_eq!(agent.line(demo_lines[5])["result"], "already_present");
    assert_eq!(agent.line(demo_lines[8])["result"], "already_present");
    let mut changed: Value = serde_json::from_str(demo_lines[8]).unwrap();
    changed["proposal"]["claim"] = json!("另一条主张");
    assert_eq!(agent.ask(changed)["error"]["code"], "id_conflict");
    let mut obs: Value = serde_json::from_str(demo_lines[5]).unwrap();
    obs["item"]["text"] = json!("different original words");
    assert_eq!(agent.ask(obs)["error"]["code"], "id_conflict");
    assert_eq!(agent.line(demo_lines[9])["result"], baseline[9]);
}

#[test]
fn rejects_wrong_scope_missing_targets_and_invented_quotes_without_partial_writes() {
    let mut agent = Agent::open();
    let demo_lines: Vec<_> = DEMO.lines().collect();
    agent.demo();
    let mut req: Value = serde_json::from_str(demo_lines[8]).unwrap();
    req["proposal"]["id"] = json!("new");
    for (field, value, expected) in [
        ("node", json!("b.uart0.rxwm"), "invalid_input"),
        ("observation", json!("absent"), "not_found"),
        (
            "quote",
            json!("测试已证明所有芯片都不产生中断"),
            "invalid_input",
        ),
        (
            "link",
            json!({"target":"missing","relation":"same","reason":"same words"}),
            "not_found",
        ),
        ("node", json!("a.spi0.rxwm"), "invalid_input"),
    ] {
        let mut invalid = req.clone();
        invalid["proposal"][field] = value;
        assert_eq!(agent.ask(invalid)["error"]["code"], expected);
    }
    let view = agent.ask(json!({"op":"inspect","observation":"run-a"}));
    assert_eq!(view["result"]["proposals"].as_array().unwrap().len(), 1);
    assert_eq!(view["result"]["proposals"][0]["id"], "p-run");
}

#[test]
fn unsupported_or_malformed_input_does_not_poison_the_next_request() {
    let mut agent = Agent::open();
    assert_eq!(agent.line("{broken")["error"]["code"], "invalid_request");
    assert_eq!(
        agent.ask(json!({"op":"lookup","clues":"RXWM2"}))["result"],
        json!([])
    );
    assert_eq!(
        agent.ask(json!({"op":"lookup","clues":"RXWM","limit":1}))["result"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
    assert_eq!(agent.ask(json!({"op":"observe","item":{"id":"x","source_ref":"note","text":"记录","scope":"unknown"}}))["error"]["code"], "not_found");
    assert_eq!(
        agent.ask(json!({"op":"inspect","observation":"x"}))["error"]["code"],
        "not_found"
    );
}

#[test]
fn model_judgments_can_link_two_sources_without_merging_or_rewriting_them() {
    let mut agent = Agent::open();
    agent.demo();
    agent.ask(json!({"op":"observe","item":{"id":"human","source_ref":"工程师笔记 #1","scope":"chip-a","text":"水位到阈值会触发接收中断。"}}));
    for relation in ["same", "supplements", "related"] {
        let proposal = json!({"id":relation,"observation":"human","node":"a.uart0.rxwm",
            "claim":"工程师对水位中断的说明","quote":"水位到阈值会触发接收中断。",
            "link":{"relation":relation,"target":"p-spec","reason":"人工录入的关系建议"}});
        assert_eq!(
            agent.ask(json!({"op":"submit","proposal":proposal}))["result"],
            "created"
        );
    }
    let view = agent.ask(json!({"op":"inspect","observation":"human"}));
    assert_eq!(view["result"]["proposals"].as_array().unwrap().len(), 3);
    assert_eq!(
        agent.ask(json!({"op":"context","node":"uart-v1.rxwm"}))["result"]["proposals"]
            .as_array()
            .unwrap()
            .len(),
        1
    );
}

#[test]
fn invalid_human_taxonomy_rejects_missing_parents_references_and_cycles() {
    use kernel_core::{Kernel, Node};
    for nodes in [
        json!([{"id":"a","label":"A","parent":"b"}]),
        json!([{"id":"a","label":"A","uses":["missing"]}]),
        json!([{"id":"a","label":"A","parent":"b"},{"id":"b","label":"B","parent":"a"}]),
        json!([{"id":"a","label":"A"},{"id":"a","label":"different A"}]),
    ] {
        assert!(Kernel::new(serde_json::from_value::<Vec<Node>>(nodes).unwrap()).is_err());
    }
}
