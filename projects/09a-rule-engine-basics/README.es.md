<!-- i18n-source-sha: 928e2fac3a9418cf812adfc2057a1ba32207199b3aadc0127f94dcb7d7ff7e88 -->
<!-- Traducción revisada de README.md. No edites contenido aquí: actualiza el inglés y vuelve a generar. Ver ../../.translation/README.md. -->

# Pista del motor de reglas, parte 1: rule-engine-basics

> Read this in [English](./README.md).

Nautilus Mutual da de alta a un cliente con tres o cuatro documentos: un pasaporte, un recibo de servicios, un estado de cuenta. Antes de que una persona revise el expediente, corren unas cuantas verificaciones. ¿El nombre del titular es el mismo en todos los documentos? ¿Cada documento trae los campos que necesitamos? El próximo trimestre cumplimiento querrá diez verificaciones más, y el siguiente, veinte.

Podrías escribir cada verificación como un comando. También estarías escribiendo el comando número veintiuno para siempre. Este pack construye otra cosa: un pequeño **motor de reglas** donde una verificación nueva es un dato nuevo, no código nuevo.

El modelo mental que lo aclara es un procesador:

- **El conjunto de instrucciones** son unos pocos comandos pequeños y parametrizados: `get-field`, `texts-equal`, `validate-shape`. Cada uno hace una sola cosa y no sabe nada de ninguna regla.
- **Una regla es un programa**, escrito como datos: qué instrucciones correr, en qué orden, conectadas a qué, y qué campo booleano es la respuesta.
- **La unidad de control** es un comando orquestador, `run-rule` (con un gemelo respaldado por pipeline, `run-rule-pipeline`). Lee una regla, ejecuta sus pasos y reporta. Nunca cambia.

Agregar una verificación significa escribir una regla. Agregar una capacidad significa escribir una instrucción nueva. El orquestador se queda exactamente como está.

**Aprenderás:** a despachar comandos hermanos por nombre con `ctx.commands.execute`, a compilar el mismo programa sobre un `ctx.pipeline` en tiempo de ejecución, a validar un programa antes de correr cualquier parte de él, y por qué cada instrucción recibe un lote.

**Tiempo:** unos cuarenta y cinco minutos.

## Requisitos previos

- Python 3.11+
- Ya hiciste el [Nivel 3](../03-claims-pipeline). Allí el pipeline se declaraba en `huitzo.yaml`; aquí se construye en tiempo de ejecución a partir de datos.
- El [CLI de Huitzo](https://github.com/Huitzo-Inc/huitzo-launcher) (opcional, solo para correr el pack contra un Hub real)

## Córrelo

```bash
cd pack
pip install -e ".[dev]"
pytest                  # pruebas sin conexión de este pack (lo que corre CI)
```

Deberías ver ochenta y una pruebas en verde. Corren sin red, sin Hub y sin modelo: este pack no llama a ningún modelo, así que cada respuesta es reproducible. El SDK no trae un mock para `ctx.commands` ni para `ctx.pipeline`, así que `tests/conftest.py` construye dos fakes pequeños que enrutan a los comandos reales de este pack.

## Qué contiene

```
pack/
  huitzo.yaml                          el manifiesto: tres instrucciones, dos orquestadores
  pyproject.toml                       dependencias y los cinco puntos de entrada de comandos
  rules/
    name-match.json                    lineal: corre en ambos orquestadores
    shape-check.json                   lineal: corre en ambos orquestadores
    name-match-with-ids.json           válida, pero no lineal: corre solo en run-rule
  samples/
    documents-match.json               tres documentos que coinciden
    documents-mismatch.json            un nombre incorrecto, un id faltante, un tipo incorrecto
  src/rule_engine_basics/
    commands/get_field.py              instrucción: leer una ruta con puntos en cada documento
    commands/texts_equal.py            instrucción: comparar texto y señalar los discrepantes
    commands/validate_shape.py         instrucción: claves y tipos requeridos
    commands/run_rule.py               unidad de control: despachar cada paso por nombre
    commands/run_rule_pipeline.py      unidad de control: compilar sobre un pipeline en ejecución
    registry.py                        la lista permitida de instrucciones
    models.py                          Rule, Step y el reporte que devuelven ambos orquestadores
    references.py                      la gramática '$paso.campo' y una verificación de tipos sencilla
    engine.py                          validar una regla, resolver referencias, ejecutar los pasos
    pipeline_compile.py                la verificación de linealidad y el compilador de etapas
  tests/                               81 pruebas sin conexión
```

Los comandos son delgados. Todo lo que decide algo (validación, resolución de referencias, compilación) es Python plano sin `ctx`, así que se prueba directamente.

## Una regla es un programa escrito como datos

```json
{
  "id": "name-match",
  "description": "The holder name is the same on every document",
  "steps": [
    {"id": "names", "use": "get-field", "with": {"path": "holder.name"}, "input": {"records": "$documents"}},
    {"id": "same", "use": "texts-equal", "input": {"values": "$names.values"}}
  ],
  "verdict": "$same.equal"
}
```

| Clave | Significado |
|-------|-------------|
| `id` | Un nombre para la regla (minúsculas, dígitos, `-`, `_`). |
| `steps[].id` | Un nombre para el paso. Los pasos posteriores y el veredicto se refieren a él. |
| `steps[].use` | La instrucción a ejecutar. Debe estar en el registro. |
| `steps[].with` | Parámetros fijos, iguales en cada ejecución. |
| `steps[].input` | Parámetros que vienen de otro lado: nombre del argumento a referencia. |
| `verdict` | Una referencia a un único campo booleano. Esa es la respuesta de la regla. |

Una **referencia** es `$documents` (los documentos con los que se corrió) o `$<id-del-paso>.<campo>` (un campo de la salida de un paso anterior). Cada instrucción devuelve un resultado pequeño y tipado, así que `$names.values` se verifica contra lo que `get-field` realmente devuelve.

## El motor revisa el programa antes de correr una sola línea

`run-rule` valida la regla completa primero. Si algo está mal, no ejecuta nada y dice por qué:

- una instrucción desconocida (una regla solo puede nombrar lo que está en `registry.py`, así que nunca puede despachar los orquestadores ni un comando arbitrario);
- un id de paso duplicado;
- una referencia a un paso que no existe, o a uno que viene después;
- una referencia a un campo que la instrucción no devuelve, con la lista de los campos que sí devuelve;
- un `with` o `input` que nombran un parámetro que la instrucción no tiene, omiten uno obligatorio o definen la misma clave en ambos;
- una entrada por lote (`records`, `values`) fijada mediante `with`: esas deben venir de `$documents` o de un paso anterior mediante `input`, de modo que cada valor, y cada índice en `failing_documents`, se rastrea hasta un documento;
- un valor fijo en `with` que incumple el modelo de argumentos de la instrucción, restricciones incluidas (un `path` vacío en `get-field` se rechaza antes de que corra algo);
- un `input` conectado a un valor del tipo equivocado, tipos de los elementos incluidos (una lista de textos no puede alimentar un parámetro que espera una lista de objetos);
- un veredicto que no es un campo booleano;
- una lista `documents` vacía: una regla sobre nada no demuestra nada, así que no se ejecuta nada.

Lo que no se puede verificar de antemano es el contenido de los documentos y los valores que un paso produce en ejecución. Eso lo valida el modelo de argumentos de la propia instrucción cuando corre, y una falla aparece como un paso fallido en el reporte, no como una excepción.

Un error en una regla no es una excepción. Obtienes un reporte normal con `passed: false`, sin pasos y con `problems` legibles:

```json
{"rule_id": "name-match", "passed": false, "engine": "commands", "steps": [],
 "failing_documents": [],
 "problems": ["Step 'same': input 'values': '$nobody' is not a step in this rule."]}
```

(Una regla que ni siquiera tiene la forma correcta, por ejemplo sin la clave `steps`, la rechaza la plataforma antes de que el comando arranque, como cualquier argumento inválido.)

## Corre una regla

Pásale una regla y unos documentos a `run-rule`. En una prueba se ve así:

```python
report = await run_rule(RunRuleArgs.model_validate({"rule": rule, "documents": documents}), ctx)
report.passed             # False
report.failing_documents  # [2]  <- el tercer documento escribe el nombre distinto
report.steps[1].output    # {"equal": False, "values": [...], "outliers": [2]}
```

El reporte tiene la misma forma en ambos orquestadores:

| Campo | Significado |
|-------|-------------|
| `passed` | El veredicto fue `true` y nada salió mal. |
| `engine` | `commands` o `pipeline`. |
| `steps` | Un registro por paso: `id`, `use`, `ok`, `output`, `duration_ms`. |
| `failing_documents` | Índices que algún paso marcó: un campo faltante, un discrepante, una falla de forma. `run-rule-pipeline` solo reporta las marcas de la última etapa, porque un pipeline devuelve únicamente su última salida. |
| `problems` | Por qué se rechazó una regla o falló un paso. Vacío en una ejecución limpia. |

Las llamadas anidadas no aparecen como pasos en la página de ejecución del Hub, así que el orquestador devuelve por sí mismo el rastro completo, paso por paso. Ese rastro es el registro de auditoría.

## Agrega una regla sin tocar código

Digamos que cumplimiento quiere "todos los documentos llevan el mismo id de titular". Eso es un archivo:

```json
{
  "id": "id-match",
  "steps": [
    {"id": "ids", "use": "get-field", "with": {"path": "holder.id"}, "input": {"records": "$documents"}},
    {"id": "same", "use": "texts-equal", "with": {"case_sensitive": true}, "input": {"values": "$ids.values"}}
  ],
  "verdict": "$same.equal"
}
```

Pásasela a `run-rule`. Sin comando nuevo, sin despliegue, sin cambios en el orquestador. `test_a_brand_new_rule_given_only_as_data_runs_with_no_code_change` hace exactamente esto.

## Agrega una instrucción en un archivo

Una capacidad nueva es un comando nuevo. Escríbelo como un comando que recibe un lote y devuelve un lote, por ejemplo `commands/amounts_below.py` con `AmountsBelowArgs`, `AmountsBelowResult` y una función `failing_indexes`, y luego:

1. Agrega una línea a `INSTRUCTIONS` en `registry.py`.
2. Declara el comando en `huitzo.yaml` y el punto de entrada en `pyproject.toml` (las mismas declaraciones que necesita cualquier comando de un pack).

Desde ese momento, cualquier regla puede usarla. `test_manifest.py` falla si una instrucción está registrada pero no declarada en `huitzo.yaml`, si un comando declarado no tiene su punto de entrada en `pyproject.toml`, o al revés.

## Dos orquestadores, un formato de regla

| | `run-rule` | `run-rule-pipeline` |
|---|---|---|
| Cómo corre | Llama a `ctx.commands.execute(step.use, args)` por cada paso, en orden. | Compila la regla en un `ctx.pipeline` y lo ejecuta. |
| Qué reglas | Cualquier conexión: un paso puede leer `$documents` o cualquier paso anterior. | Solo reglas lineales. |
| Qué devuelve | La salida completa y las marcas de cada paso. | Una etapa registrada por paso, pero solo la salida y las marcas de la última etapa. |
| Úsalo cuando | Quieres la opción flexible por defecto. | Tu regla es una línea recta y quieres que la plataforma registre cada etapa. |

Un pipeline es estrictamente lineal y conecta las etapas por nombre de clave: una etapa recibe `{**config, **previous_output}`. Por eso una regla compila solo cuando el paso uno lee `$documents`, cada paso posterior lee únicamente el paso inmediatamente anterior mediante un campo con el mismo nombre que el argumento, y el veredicto lee el último paso. `name-match` cumple, y compila exactamente a esto:

```
stage "names"  rule-engine-basics:get-field    config {"path": "holder.name"}
stage "same"   rule-engine-basics:texts-equal  config {}
```

`name-match-with-ids` es válida pero lee `$documents` dos veces, así que el orquestador de pipeline la rechaza con un problema claro y te indica usar `run-rule`. Ambos orquestadores dan el mismo veredicto en las reglas lineales; una prueba lo demuestra.

## Por qué cada instrucción recibe un lote

Un despacho mediante `ctx.commands.execute` no es gratis: en un Hub alojado cada uno cuesta aproximadamente un segundo (medido, no una cifra exacta). Una instrucción que revisara un documento a la vez convertiría una regla sobre cincuenta documentos en cientos de despachos. Por eso cada instrucción recibe una lista y devuelve una lista (`get-field` lee un campo de todos los documentos a la vez; `texts-equal` compara el lote completo y señala los discrepantes; `texts-equal` compara textos y números como texto sin espacios y sin distinguir mayúsculas por defecto; un valor faltante, o cualquier booleano, objeto o arreglo, nunca es igual a nada, así que un documento sin el campo no puede pasar por omisión; cuando ningún valor es compartido por más de un documento, o dos grupos empatan, se marcan todos los documentos, y con una mayoría clara solo la minoría). El costo de una regla crece con el número de pasos que tiene, nunca con el número de documentos. `test_dispatches_equal_steps_whatever_the_number_of_documents` lo comprueba con 1, 3 y 300 documentos.

## Qué sigue

Este peldaño corre una regla que tú le entregas. Dos seguimientos:

- **[09b](../09b-rule-engine-documents):** documentos y reglas guardadas, para que las reglas vivan en la plataforma y las corras por nombre.
- **[09c](../09c-rule-engine-governed):** lógica anidada (grupos dentro de grupos, y `not`), reglas construidas a partir de reglas y una instrucción de IA gobernada, para que un modelo pueda ser un paso de una regla sin ser dueño del veredicto.

## Córrelo de verdad

> Primero cámbiale el alcance: el ejemplo usa la organización `@reef`, que no es tuya. Cambia `namespace:` en `huitzo.yaml` por una organización tuya y ejecuta `huitzo pack sync` antes de publicar. Consulta [Ejecuta en tu propio Hub](../../README.es.md#ejecuta-en-tu-propio-hub).

```bash
huitzo login
huitzo run @your-org/rule-engine-basics/run-rule --args '{
  "rule": {"id": "name-match", "steps": [
    {"id": "names", "use": "get-field", "with": {"path": "holder.name"}, "input": {"records": "$documents"}},
    {"id": "same", "use": "texts-equal", "input": {"values": "$names.values"}}],
   "verdict": "$same.equal"},
  "documents": [{"holder": {"name": "Ana Ruiz"}}, {"holder": {"name": "Ana Ruis"}}]
}'
```
