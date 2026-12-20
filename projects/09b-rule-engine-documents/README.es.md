<!-- i18n-source-sha: 52cb11d2059af787795b6db46385c6dc5ed4c4f93dc63f4d3adba611c3f1a5ca -->
<!-- Traducción revisada de README.md. No edites contenido aquí: actualiza el inglés y vuelve a generar. Ver ../../.translation/README.md. -->

# Pista del motor de reglas, parte 2: rule-engine-documents

> Read this in [English](./README.md).

En la [parte 1](../09a-rule-engine-basics) Nautilus Mutual podía revisar los documentos de un cliente con una regla, siempre que alguien le entregara al motor tanto la regla como los documentos en línea. Ahora el equipo de cumplimiento quiere usarlo. Los documentos están en una carpeta del almacenamiento de archivos del tenant. Las reglas son suyas: las escriben, las guardan y esperan que sigan ahí mañana. Y antes de escribir una regla quieren ver qué puede hacer el motor, sin leer su código fuente.

Este pack cierra esas brechas sin tocar la forma del motor. El mismo modelo de procesador se mantiene:

- **El conjunto de instrucciones** crece en una (`normalize-text`) y ahora publica un **catálogo**, para que cualquiera vea qué puede usar una regla.
- **Las reglas** se guardan por tenant, y se rechazan al guardarlas si no son válidas.
- **La unidad de control**, `run-ruleset`, lee la carpeta una sola vez, corre todas las reglas guardadas sobre ella y responde con **evidencia**: qué archivo falló qué regla, y por qué, en palabras.

**Aprenderás:** a leer documentos con `ctx.files`, a guardar registros por tenant con una colección de estado declarada, a publicar un catálogo en JSON Schema desde los propios comandos, y a convertir "falló el documento 2" en "`utility-bill.json`: address: expected string, got number".

**Tiempo:** aproximadamente una hora.

## Requisitos previos

- Python 3.11+
- Ya hiciste la [parte 1](../09a-rule-engine-basics). Este pack lleva su motor adelante y no repite la explicación: instrucciones, reglas como datos, verificación de referencias.
- El [CLI de Huitzo](https://github.com/Huitzo-Inc/huitzo-launcher) (opcional, solo para correr el pack contra un Hub real)

## Córrelo

```bash
cd pack
pip install -e ".[dev]"
pytest                  # pruebas sin conexión de este pack (lo que corre CI)
```

Deberías ver noventa y ocho pruebas en verde. Corren sin red, sin Hub y sin modelo. El almacenamiento es el almacenamiento en memoria del propio SDK (`huitzo_sdk.testing`), así que las reglas guardadas se comportan exactamente como en un Hub, incluido el alcance por tenant. El SDK no trae un mock para `ctx.files` ni para `ctx.commands`, así que `tests/conftest.py` construye dos fakes pequeños.

## Qué contiene

```
pack/
  huitzo.yaml                          manifiesto: permisos de archivos, la colección rules, 12 comandos
  pyproject.toml                       dependencias y los puntos de entrada de los comandos
  rules/                               reglas de ejemplo en JSON (name-match, shape-check, both-checks, either-check)
  samples/                             documentos de ejemplo usados por las pruebas
  src/rule_engine_documents/
    commands/get_field.py              instrucción: leer una ruta con puntos en cada documento
    commands/texts_equal.py            instrucción: comparar texto, señalar los discrepantes
    commands/validate_shape.py         instrucción: claves y tipos requeridos
    commands/normalize_text.py         instrucción: quitar acentos, colapsar espacios, minúsculas
    commands/seed_documents.py         escribir los documentos de ejemplo en el almacenamiento de archivos
    commands/load_documents.py         leer una carpeta de documentos JSON
    commands/rules.py                  save-rule, list-rules, get-rule, delete-rule
    commands/list_instructions.py      el catálogo
    commands/run_ruleset.py            unidad de control: reglas guardadas sobre una carpeta, con evidencia
    registry.py                        la lista permitida de instrucciones
    engine.py, references.py           validar una regla, resolver referencias, ejecutar los pasos
    evidence.py                        convertir índices marcados en archivos y razones
    store.py                           las reglas guardadas del tenant, como colección declarada
  tests/                               98 pruebas sin conexión
```

Aquí vive un solo estilo de orquestador, el que despacha comandos con `ctx.commands`. El orquestador respaldado por pipeline está en la [parte 1](../09a-rule-engine-basics).

## Los documentos vienen del almacenamiento de archivos

`seed-documents` escribe tres documentos de ejemplo de alta de cliente en una carpeta (por defecto `rule-engine/onboarding/`), para que el ejemplo corra en un Hub nuevo. Dos están mal a propósito: el estado de cuenta escribe distinto el nombre del titular, y el recibo de servicios trae un número donde debería ir la dirección.

`load-documents` lee una carpeta con `ctx.files.list` y `ctx.files.read_json`. Un archivo que no es un objeto JSON no provoca una falla: aparece en una lista `skipped` con la razón, y la ejecución del conjunto de reglas lo reporta.

```json
{"records": [{...}, {...}], "paths": ["rule-engine/onboarding/bank-statement.json", "..."], "skipped": []}
```

`records[i]` siempre viene de `paths[i]`. Esa correspondencia es lo que hace posible la evidencia más adelante.

## Las reglas se guardan por tenant, y se revisan primero

`save-rule` corre las mismas verificaciones estáticas de la parte 1 (instrucción desconocida, referencia inválida, tipo incorrecto, veredicto no booleano, etc.) y **se niega a guardar una regla inválida**. Obtienes `saved: false` y `problems` legibles, y no se escribe nada. Una regla válida se guarda; guardar el mismo id otra vez la reemplaza y lo dice (`replaced: true`).

`list-rules`, `get-rule` y `delete-rule` hacen lo que dicen. `get-rule` devuelve la regla como el JSON que escribió una persona.

Las reglas viven en una colección de estado declarada, `rules`, con `scope: tenant`:

```yaml
state:
  collections:
    - name: rules
      scope: tenant
      key_prefix: rules
      model: "rule_engine_documents.models:Rule"
```

El alcance por tenant significa que todos en el tenant ven las mismas reglas y ningún otro tenant las ve. El código lee la colección con `ctx.storage.collection(...)`, que además oculta las claves totalmente calificadas bajo las que la plataforma guarda los datos, así que `list-rules` devuelve ids simples. Una prueba verifica ambas cosas: la clave estilo Hub es larga, el id que recibes es `name-match`.

## El catálogo: ¿qué puede usar una regla?

`list-instructions` devuelve, por cada instrucción del registro, su nombre, descripción y el contrato como JSON Schema, tomado directamente de los modelos del propio comando:

```json
{
  "name": "get-field",
  "description": "Instruction: read one dotted-path field from every document in a batch.",
  "inputs": ["records"],
  "parameters": ["path"],
  "outputs": ["values", "missing"],
  "args_schema": {"properties": {"records": {...}, "path": {"minLength": 1, "type": "string", ...}}, "required": ["records", "path"]},
  "returns_schema": {"properties": {"values": {...}, "missing": {...}}}
}
```

`inputs` son los argumentos que una regla conecta desde `$documents` o un paso anterior (`input`). `parameters` son los que fija con un valor (`with`). `outputs` es lo que un paso posterior o el veredicto pueden referenciar. Una interfaz para construir reglas tiene todo lo que necesita para ofrecer los campos correctos, y una persona que escribe JSON a mano puede leer la misma respuesta. El catálogo lista exactamente el registro: el orquestador, `save-rule` y los demás no son instrucciones, así que no aparecen y una regla no puede nombrarlos.

## Corre un conjunto completo de reglas

```json
{"prefix": "rule-engine/onboarding/", "rule_ids": null}
```

`rule_ids: null` corre todas las reglas guardadas. `run-ruleset` carga los documentos **una sola vez** y luego corre cada regla sobre los mismos registros. El costo es un despacho para cargar más uno por cada paso de cada regla, así que agregar documentos a la carpeta no agrega nada. Sobre la carpeta de ejemplo, con `name-match` y `shape-check` guardadas:

```json
{
  "prefix": "rule-engine/onboarding/",
  "documents": ["rule-engine/onboarding/bank-statement.json",
                "rule-engine/onboarding/passport.json",
                "rule-engine/onboarding/utility-bill.json"],
  "passed": false,
  "evidence": [
    {"path": "rule-engine/onboarding/bank-statement.json", "rule_id": "name-match",
     "step_id": "same", "problem": "holder.name differs from the other documents"},
    {"path": "rule-engine/onboarding/utility-bill.json", "rule_id": "shape-check",
     "step_id": "shape", "problem": "address: expected string, got number"}
  ],
  "problems": []
}
```

El reporte propio de cada regla (pasos, salidas, duraciones) está en `rules`. La evidencia es lo que lee una persona: archivo, regla, paso, razón. Un campo faltante se lee "missing field holder.name".

`passed` es verdadero solo cuando todas las reglas pasaron y todos los archivos se pudieron leer. Estos casos no hacen fallar la ejecución; se reportan en `problems`:

- no hay reglas guardadas, un id de regla desconocido o una carpeta vacía: la ejecución se rechaza;
- un archivo de la carpeta que no es un objeto JSON: se nombra en `problems` y la ejecución no pasa;
- una regla que era válida al guardarse pero ya no lo es (por ejemplo, se quitó una instrucción): esa regla recibe un reporte fallido con las razones, y las demás reglas siguen corriendo.

## Una instrucción más, y lógica plana en el veredicto

`normalize-text` limpia un lote de valores para poder compararlos con justicia: quita acentos, colapsa tramos de espacios y pasa a minúsculas (cada opción se puede desactivar). Todo lo que no sea texto o número sale como null. El `name-match` de ejemplo la usa entre `get-field` y `texts-equal`, así que "José Ruiz", "  jose  RUIZ " y "Jose Ruiz" son la misma persona.

Un veredicto es una sola referencia o una combinación plana de referencias:

```json
"verdict": {"all": ["$same-name.equal", "$same-id.equal"]}
"verdict": {"any": ["$same-name.equal", "$same-id.equal"]}
```

Cada referencia debe ser un campo booleano, y todas se revisan antes de guardar o correr la regla. El anidamiento y `not` no están aquí: llegan en 09c.

## Qué sigue

**09c** viene a continuación: lógica anidada (grupos dentro de grupos, y `not`) y una instrucción de IA gobernada, para que un modelo pueda ser un paso de una regla sin ser dueño del veredicto.

## Córrelo de verdad

> Primero cámbiale el alcance: el ejemplo usa la organización `@reef`, que no es tuya. Cambia `namespace:` en `huitzo.yaml` por una organización tuya y ejecuta `huitzo pack sync` antes de publicar. El pack necesita almacenamiento de archivos en tu Hub. Consulta [Ejecuta en tu propio Hub](../../README.es.md#ejecuta-en-tu-propio-hub).

```bash
huitzo login
huitzo run @your-org/rule-engine-documents/seed-documents --args '{}'
huitzo run @your-org/rule-engine-documents/list-instructions --args '{}'
huitzo run @your-org/rule-engine-documents/save-rule --args '{
  "rule": {"id": "shape-check", "steps": [
    {"id": "shape", "use": "validate-shape",
     "with": {"required": {"holder": "object", "address": "string", "amount": "number"}},
     "input": {"records": "$documents"}}],
   "verdict": "$shape.valid"}
}'
huitzo run @your-org/rule-engine-documents/run-ruleset --args '{"prefix": "rule-engine/onboarding/"}'
```
