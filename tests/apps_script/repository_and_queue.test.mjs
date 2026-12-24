// Testa os módulos Apps Script com substitutos dos serviços do Google.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import vm from "node:vm";

function load(file, extra = {}) {
    let n = 0;
    const context = vm.createContext({
        Utilities: { getUuid: () => String(++n) },
        ...extra,
    });
    vm.runInContext(
        readFileSync(new URL("../../src/apps_script/" + file, import.meta.url), "utf8"),
        context,
    );
    return (expression) => vm.runInContext(expression, context);
}

function repository(rows) {
    const sheet = {
        getLastColumn: () => rows[0]?.length ?? 0,
        getLastRow: () => rows.length,
        getRange: (r, c, h = 1, w = 1) => ({
            getValues: () => rows.slice(r - 1, r - 1 + h).map((x) => x.slice(c - 1, c - 1 + w)),
            setValue: (v) => { rows[r - 1][c - 1] = v; },
            clearContent: () => { rows[r - 1] = rows[r - 1].map(() => ""); },
        }),
        appendRow: (row) => rows.push(Array.from(row)),
    };
    const run = load("sheet_repository.js", {
        SpreadsheetApp: {
            openById: () => ({ getSheetByName: (name) => (name === "a" ? sheet : null) }),
        },
    });
    return run("SheetRepository");
}

test("fila: critica sai antes das demais", () => {
    const queue = load("job_queue.js")("JobQueue");
    for (const p of ["normal", "baixa", "alta", "critica", "desconhecida"]) {
        queue.enfileirar({ tipo: p, prioridade: p });
    }
    const order = [];
    for (let job = queue.dequeue(); job; job = queue.dequeue()) order.push(job.tipo);
    assert.deepEqual(order, ["critica", "alta", "normal", "desconhecida", "baixa"]);
});

test("fila: cancelar job ainda não iniciado fica registrado", () => {
    const queue = load("job_queue.js")("JobQueue");
    const id = queue.enfileirar({ tipo: "x" });
    queue.cancelar(id);
    assert.equal(queue.status(id).estado, "canceled");
    assert.equal(queue.dequeue(), null);
});

test("planilha: 0 e false são gravados", () => {
    const rows = [["id", "qtd", "presente", "obs"]];
    const repo = repository(rows);
    repo.insert("s", "a", { id: 1, qtd: 0, presente: false });
    assert.deepEqual(rows[1], [1, 0, false, ""]);
});

test("planilha: texto não vira fórmula", () => {
    const rows = [["a", "b"]];
    const repo = repository(rows);
    repo.insert("s", "a", { a: "=1+1", b: "+55" });
    repo.update("s", "a", 2, { b: "=IMPORTXML()" });
    assert.deepEqual(rows[1], ["'=1+1", "'=IMPORTXML()"]);
});

test("planilha: linha removida não é contada nem listada", () => {
    const repo = repository([["id"], [1], [2]]);
    repo.remove("s", "a", 2);
    assert.equal(repo.count("s", "a"), 1);
    assert.deepEqual(repo.findAll("s", "a").map((r) => r.id), [2]);
});

test("planilha: cabeçalho protegido e aba inexistente avisada", () => {
    const rows = [["id"], [1]];
    const repo = repository(rows);
    assert.throws(() => repo.remove("s", "a", 1), /Linha de dados inválida/);
    assert.throws(() => repo.update("s", "a", 1, { id: 9 }), /Linha de dados inválida/);
    assert.throws(() => repo.insert("s", "outra", { id: 1 }), /Aba inexistente/);
    assert.deepEqual(rows[0], ["id"]);
});
