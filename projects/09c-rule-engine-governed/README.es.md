<!-- i18n-source-sha: 7f21ee4874eaefd3eb59aad7310224890df6fffa2d9ab237b6201c97bb903ad9 -->
<!-- Traducción revisada de README.md. No edites contenido aquí: actualiza el inglés y vuelve a generar. Ver ../../.translation/README.md. -->

# Pista del motor de reglas, parte 3: rule-engine-governed

> Read this in [English](./README.md).

En la [parte 2 (09b)](../09b-rule-engine-documents) el equipo de cumplimiento de Nautilus Mutual consiguió un motor de reglas con el que se puede vivir: documentos en una carpeta, reglas guardadas, un catálogo y evidencia por archivo. Entonces llegan las preguntas del regulador. ¿Puede una regla decir "los nombres coinciden, y o bien la dirección o bien el id coinciden, y *no* es cierto que hayamos marcado a este cliente"? ¿Puede la verificación de identidad ser una sola regla que reutilice la de nombres que alguien ya escribió? Los nombres de las cartas de bienvenida son texto libre: ¿puede el motor leerlos sin que nadie confíe en un modelo? Y dentro de seis meses, cuando un auditor pregunte "¿por qué el cliente 4412 aprobó en marzo?", ¿qué le mostramos?

Este pack responde las cuatro, y la lección cabe en una frase: **un paso de IA es solo otra instrucción del conjunto, y el código determinista sigue siendo dueño del veredicto.**

- **Lógica anidada.** Un veredicto es una expresión: una referencia, o `all`, `any` y `not` sobre otras expresiones.
- **Reglas construidas a partir de reglas.** Un paso puede ejecutar otra regla guardada sobre los mismos documentos.
- **Una instrucción de IA gobernada**, `extract-entity`. El modelo propone un valor; el código determinista lo conserva solo si el documento realmente lo contiene.
- **Tres resultados**: `pass`, `fail` y `needs_review`. Un veredicto que descansa solo en el paso de IA nunca lo decide ella: pasa a una persona.
- **Versiones y un registro de auditoría.** Cada regla guardada tiene una versión y un hash de su contenido. Cada ejecución que se lleva a cabo escribe un registro: qué documentos (por huella), qué versiones de reglas, cada paso (huellas, no texto) y si se llamó al modelo.

**Aprenderás:** cómo poner un modelo dentro de un sistema gobernado sin dejar que decida, cómo verificar la salida de un modelo con código simple, en qué se distingue un resultado de tres estados de un booleano y cómo hacer que cada ejecución sea auditable a partir de un registro guardado.

**Tiempo:** unos noventa minutos.

## Requisitos previos

- Python 3.11+
- Ya hiciste la [parte 1](../09a-rule-engine-basics) y la [parte 2](../09b-rule-engine-documents). Este pack lleva su motor adelante y no repite la explicación: instrucciones, reglas como datos, reglas guardadas, evidencia.
- La [CLI de Huitzo](https://github.com/Huitzo-Inc/huitzo-launcher) (opcional, solo para correr el pack contra un Hub real)

## Córrelo

```bash
cd pack
pip install -e ".[dev]"
pytest                  # pruebas sin conexión de este pack (lo que corre CI)
```

Deberías ver doscientas sesenta y nueve pruebas en verde. Corren sin red, sin Hub y sin modelo: `ctx.llm` es un simulacro, así que cada prueba controla exactamente qué responde el "modelo", incluidas respuestas que mienten. El almacenamiento es el propio almacenamiento en memoria del SDK (`huitzo_sdk.testing`), así que las reglas guardadas y los registros de ejecución se comportan como en un Hub, incluido el alcance por tenant.

## Qué hay dentro

```
pack/
  huitzo.yaml                          manifiesto: permisos de llm y archivos, dos colecciones, 15 comandos, Policy Card
  pyproject.toml                       dependencias y puntos de entrada de los comandos
  rules/                               reglas de ejemplo en JSON (name-match, letter-name-match, identity-check, ...)
  samples/                             documentos de ejemplo usados por las pruebas
  src/rule_engine_governed/
    commands/extract_entity.py         instrucción: el paso de IA (una llamada por lote)
    commands/get_field.py, texts_equal.py, validate_shape.py, normalize_text.py   las demás instrucciones
    commands/seed_documents.py, load_documents.py     documentos en el almacenamiento de archivos (load añade una huella por archivo)
    commands/rules.py                  save-rule (versiones), list-rules, get-rule, delete-rule (dependientes)
    commands/run_ruleset.py            unidad de control: reglas guardadas sobre una carpeta, evidencia, registro de auditoría
    commands/runs.py                   get-run, list-runs
    commands/list_instructions.py      el catálogo
    verify.py                          la evaluación determinista de la salida del modelo
    outcome.py                         la decisión de tres estados, en un solo lugar
    verdict.py, composition.py         árboles de veredicto anidados; reglas construidas a partir de reglas (ciclos, profundidad)
    audit.py, runtime.py               construyen el registro de la ejecución; el reloj y la fuente de ids (reemplazables en pruebas)
    registry.py, engine.py, references.py, evidence.py, store.py
  tests/                               269 pruebas sin conexión
```

## Qué cambió respecto a la parte 2

Todo lo que funcionaba en 09b sigue funcionando. Estos comportamientos cambiaron, a propósito:

- Los reportes llevan `outcome` (`pass`, `fail` o `needs_review`). `passed` sigue ahí y es verdadero solo cuando el resultado es `pass`.
- Un veredicto puede anidarse. La forma plana `{"all": [...]}` sigue siendo válida.
- Las reglas guardadas llevan versión y hash, así que las reglas guardadas por 09b no se pueden leer aquí: vuelve a guardarlas.
- `save-rule` devuelve `version` y `hash`. `delete-rule` se rechaza mientras otra regla guardada ejecute la que quieres borrar.
- `load-documents` también devuelve una lista `digests` (un sha256 por archivo).
- `run-ruleset` escribe un registro de auditoría y devuelve su `run_id`. Ahora necesita el permiso `llm:complete` y registra con nivel de auditoría `detailed`.
- La evidencia ahora también aparece para las reglas que necesitan a una persona, no solo para las que fallaron. Un hallazgo que llegó a través de una regla ejecutada como paso lleva `via` (la regla padre), y cada hallazgo aparece una sola vez.
- `failing_documents` enumera solo los documentos marcados por pasos que nunca tocan datos derivados de IA, así que la salida del modelo no puede cambiarla. Lo que marcaron los pasos derivados de IA (atípicos, valores sin verificar) está en `suggested_documents`, una nota para quien revisa.
- Una regla usada en dos lugares de una misma ejecución se ejecuta una vez, y ambos lugares reciben el mismo resultado.
- Una regla cuyo contenido guardado no coincide con su hash registrado se reporta y no se ejecuta.
- `delete-rule` también se rechaza mientras alguna regla guardada no se pueda leer, porque entonces nada demuestra que ninguna dependa de la que quieres borrar.

## Veredictos anidados

Un veredicto era una referencia o una lista plana `all`/`any`. Ahora es un árbol de expresiones:

```json
"verdict": {"all": ["$structured.passed",
                    {"any": ["$letter.passed", "$same-id.equal"]},
                    {"not": "$letter.needs_review"}]}
```

`all` es verdadero cuando todos sus operandos lo son, `any` cuando al menos uno lo es y `not` invierte un operando. Los operandos son referencias u otras expresiones. Todo se revisa antes de guardar o correr la regla: cada hoja debe ser una referencia booleana a una salida real de un paso, ningún `all` o `any` puede estar vacío (un `all` vacío sería verdadero por vacuidad, y un aprobado vacuo es justo lo que un motor gobernado no debe producir) y el árbol puede tener como máximo cinco niveles. Un nodo mal formado (dos operadores a la vez, `not` con una lista) se rechaza al leer la regla.

## Reglas construidas a partir de reglas

```json
{"id": "identity", "use": "rule", "rule": "name-match"}
```

Un paso con `use: "rule"` ejecuta otra regla **guardada** sobre los mismos documentos y expone dos booleanos a las referencias: `passed` y `needs_review`. No es el despacho de un orquestador: el motor ejecuta los pasos de la subregla, y esos se despachan como siempre. Una regla sigue sin poder nombrar `run-ruleset` ni ningún otro comando que no esté en el conjunto de instrucciones.

Las reglas que usan reglas necesitan barandillas, y se revisan **al guardar**:

- la regla referenciada debe existir;
- sin ciclos: `a -> a`, `a -> b -> a`, `a -> b -> c -> a` se rechazan, con el ciclo escrito completo;
- el anidamiento llega como máximo a tres niveles.

Y se vuelven a revisar **al ejecutar**, porque una subregla guardada puede cambiar o desaparecer después de guardar la regla padre. Una regla que no puede correr explica por qué, y nunca rompe la ejecución. `delete-rule` se niega a borrar una regla que otras reglas guardadas ejecutan, y las enumera.

## Un paso de IA es solo otra instrucción

`extract-entity` recibe un lote de texto libre (uno por documento) y el nombre de lo que hay que encontrar, por ejemplo `"the full name of the account holder"`. Vive en el registro junto a `get-field` y `texts-equal`, aparece en el catálogo igual que ellas y se conecta con los mismos `input` y `with`:

```json
{"id": "found", "use": "extract-entity",
 "with": {"entity": "the full name of the account holder"},
 "input": {"values": "$letters.values"}}
```

Lo que la hace gobernada:

1. **Una sola llamada al modelo para todo el lote**, nunca una por documento. `ctx.llm.complete(prompt=..., profile="default", schema=...)`: un perfil (el Hub decide el modelo) y un esquema Pydantic para que la respuesta sea un objeto validado. El texto que no sea una cadena no vacía nunca se envía al modelo.
2. **El modelo solo propone.** Sus respuestas pasan por una comprobación determinista (`verify.py`) antes de que nada más las vea. Un valor se conserva solo si es una secuencia de **palabras completas del texto de ese mismo documento**, de al menos tres caracteres. La comparación recorta los extremos, colapsa las secuencias de espacios, ignora mayúsculas y normaliza Unicode. **Los acentos siguen siendo significativos**: "Jose" no se encuentra en un texto que dice "José". Quitarlos aquí dejaría que el modelo reescribiera un nombre en silencio y aun así quedara "verificado". Compara nombres con tolerancia después, con `normalize-text`, donde la regla lo deja a la vista. Esta comprobación trata de la calidad de la evidencia. **No** es lo que mantiene seguro el veredicto: un modelo siempre puede devolver una palabra real que todos los documentos comparten. Eso se resuelve en la sección siguiente.
3. Todo lo demás se vuelve `null`, y su índice va en `unverified`.
4. **Nunca lanza una excepción.** Un error del modelo, un número equivocado de respuestas o una entrada que no es texto: cada índice afectado queda `unverified` y la regla sigue.

La llamada pasa `temperature=0` (lo acepta el SDK mínimo, 1.11.0) para que el mismo texto dé la misma propuesta tantas veces como el modelo lo permita. El resultado es `{values, unverified, model_calls}`, más los datos que conserva el registro de auditoría (`profile`, `prompt_sha256`, `proposals`, `proposal_digests`). `model_calls` es 0 o 1; existe para que el registro de auditoría diga si el modelo participó.

## Tres resultados

Cada reporte de regla tiene `outcome`: `pass`, `fail` o `needs_review`. La decisión vive en un solo lugar (`outcome.py`). El árbol del veredicto se evalúa en **lógica de tres valores**: verdadero, falso o *desconocido*.

- Una hoja es **desconocida** cuando el paso que lee está **contaminado por IA**: es una instrucción de IA (una bandera en el registro), o alguna de sus entradas se remonta, a través de `normalize-text` y similares, a la salida de una instrucción de IA, verificada o no. La hoja `passed` de una subregla lleva el resultado de esa subregla: pass es verdadero, fail es falso, needs_review es desconocido.
- `all` es falso si algún operando es falso, si no desconocido si alguno es desconocido, si no verdadero. `any` es verdadero si algún operando es verdadero, si no desconocido si alguno es desconocido, si no falso. `not` intercambia verdadero y falso y deja el desconocido como está.
- El resultado es `pass` para verdadero, `fail` para falso y `needs_review` para desconocido. Una ejecución que no pudo completarse es `fail`.

¿Por qué no basta con revisar lo que devolvió el modelo? Porque ninguna revisión cierra el hueco. Si el modelo responde "ru" en cada carta, cada respuesta es parte de su propio texto y la comparación ve cadenas iguales. Una palabra real que todos los documentos comparten funciona igual. Por eso el veredicto nunca puede descansar solo en el modelo:

| veredicto | la hoja de IA | la otra hoja | resultado |
|---|---|---|---|
| `any(ids-agree, ai-leaf)` | desconocida | los ids coinciden: verdadero | `pass` (deciden los ids) |
| `any(ids-agree, ai-leaf)` | desconocida | los ids no coinciden: falso | `needs_review` |
| `all(shape-ok, ai-leaf)` | desconocida | forma rota: falso | `fail` (decide la forma) |
| `all(shape-ok, ai-leaf)` | desconocida | forma correcta: verdadero | `needs_review` |
| `ai-leaf` sola | desconocida | ninguna | `needs_review`, siempre |

Lo que encontró la IA no se tira. Una regla que necesita a una persona lleva `suggested`: el veredicto verdadero o falso simple, como si el modelo tuviera razón. Es una nota para quien revisa, nunca un resultado, y es nulo en `pass` y `fail`. La evidencia de un hallazgo que viene de datos derivados de IA dice "AI suggestion: letter differs from the other documents". Un valor sin verificar dice "letter: could not verify the extracted value against the document."

Dos consecuencias, ambas probadas:

- Una regla sin paso de IA nunca puede ser `needs_review`.
- Una regla cuyo veredicto no lee el paso de IA no se ve afectada por él.

El modelo nunca puede producir por sí solo un `pass` ni un `fail`. Las pruebas le dan a la regla de IA de ejemplo decenas de respuestas adversarias (cantidades equivocadas, vacías, fragmentos, palabras compartidas, ecos de instrucciones, un error del modelo) sobre documentos que difieren y documentos que coinciden, y ninguna aprueba. `not` tampoco lo disimula: `not(desconocido)` es desconocido.

Para una ejecución completa, el resultado global es el peor de sus reglas: cualquier `fail` gana, luego cualquier `needs_review`, y si no `pass`. Un archivo omitido o un fallo de auditoría nunca es un aprobado.

### Lo que la comprobación de texto no detecta

Comprobar que un valor aparece en su documento es barato y útil, y tiene límites:

- Un documento que contiene la cadena objetivo como una **instrucción inyectada** puede orientar lo que propone el modelo. El valor se encontrará, porque está en el texto.
- Un trozo de texto real que **nombra a la entidad equivocada** (el beneficiario en lugar del titular) también se encuentra.
- Un valor que pertenece a **otro documento** pero que también aparece en este se encuentra.

Ninguno de estos casos puede provocar ya un `pass` ni un `fail`, porque todo veredicto que depende del modelo pasa a una persona con una sugerencia adjunta. Solo pueden cambiar lo que dice la sugerencia.

## Versiones y registro de auditoría

`save-rule` guarda la regla con una **versión** y un **hash** (sha256 de su JSON canónico, así que el orden de las claves y el formato no importan). Guardar contenido idéntico conserva la versión; cualquier cambio la incrementa. `get-rule` y `list-rules` muestran ambos. El hash guardado se recalcula en cada lectura: una regla que ya no coincide con él se reporta y no se ejecuta. Si se vuelve a guardar una regla almacenada que no se puede leer, empieza de nuevo en la versión 1, así que el hash, y no el número de versión, es la identidad que registra una ejecución. La versión de una regla padre **no** cambia cuando cambia una regla que ella ejecuta. Los `used_rules` del registro de la ejecución, con la versión y el hash exactos de cada regla usada, son lo que las fija.

Cada ejecución que se lleva a cabo escribe **un registro**; `run-ruleset` lo guarda en una segunda colección de tenant, `runs`, y devuelve su `run_id`. `get-run` lee uno; `list-runs` los resume, del más reciente al más antiguo. Un registro contiene:

- el id de la ejecución, la hora UTC y el prefijo de la carpeta;
- cada documento: ruta y una huella sha256 de su contenido (JSON canónico, así que reformatear un archivo no la cambia, y editarlo sí);
- cada regla usada, subreglas incluidas, con su versión y su hash;
- cada paso: la instrucción, sus parámetros fijos y su salida, con cada elemento de `values` y `records` sustituido por una huella sha256 (el nulo sigue siendo nulo), conservando tal cual los campos del veredicto (`equal`, `outliers`, `missing`, `unverified`, fallos). Las listas se cortan en 200 elementos, y el registro nombra cualquier campo que cortó;
- para el paso de IA además: la entidad pedida, el perfil, un sha256 del prompt, cuántas respuestas volvieron, una huella de cada una y qué documentos se verificaron. Si la llamada al modelo lanzó una excepción, solo se guarda el nombre del tipo, de modo que "el modelo se negó" se lee distinto de "el valor no estaba en el texto". Un paso fallido se registra como su tipo de error y un sha256 del mensaje, nunca el mensaje, porque los mensajes pueden repetir valores de entrada;
- si se llamó al modelo, el resultado de cada regla y el resultado global.

Eso basta para responder al auditor: este contenido de documentos, con estas versiones exactas de las reglas, produjo esta respuesta, y el modelo participó o no. Es un rastro de auditoría, no una repetición exacta: un modelo puede responder distinto la próxima vez, y por eso el registro guarda huellas de lo que propuso.

**Qué contiene un registro de ejecución y qué no.** Contiene rutas de archivos, razones de fallo (rutas de campos, tipos, "differs from the other documents"), ids, versiones y hashes de reglas, y la descripción de la entidad de la regla. No contiene texto de documentos ni valores extraídos, solo huellas de ellos. Las huellas de valores cortos o adivinables (un nombre, un id) aun así las puede comprobar quien tenga una conjetura, así que trata el registro como sensible de todos modos.

El id de la ejecución y el reloj son reemplazables (`runtime.py`), y así las pruebas obtienen registros deterministas. Si el registro **no se puede escribir**, la ejecución no aprueba: recibes `outcome: fail`, sin `run_id` y con un problema que lo dice. Un aprobado sin auditar es lo único que este pack se niega a producir. Una ejecución rechazada antes de correr cualquier regla (prefijo inválido, id de regla desconocido, carpeta vacía) no escribe registro.

## El manifiesto y la Policy Card

```yaml
permissions: [llm:complete, files:read, files:write]
services:
  llm:
    required: true
    requirements: {min_context: 8000, capabilities: [structured_output]}
policy:
  autonomy: suggest
  allowed_actions: [llm:complete, files:read, files:write]
  audit: {level: detailed}
```

El pack pide una **capacidad** (`structured_output`), nunca el nombre de un modelo, y siempre usa `profile="default"`. `autonomy: suggest` significa que reporta y nunca modifica un documento. Las dos colecciones, `rules` y `runs`, se declaran con `scope: tenant`, y cada comando indica qué lee y qué escribe.

## Qué necesita un Hub con modelo

Límites honestos:

- Todo salvo la llamada real al modelo se prueba sin conexión. El modelo es un simulacro, y ese es el punto: la evaluación y la lógica de resultados están escritas para cumplirse con cualquier respuesta que un modelo pudiera dar. Las pruebas cubren respuestas equivocadas, inventadas, copiadas, ausentes y hostiles.
- Para correr `extract-entity` de verdad necesitas un Hub cuyo perfil `default` se resuelva a un modelo con salida estructurada. Sin uno, una regla que lo use devuelve `needs_review` (todos los índices sin verificar), que es la respuesta segura, no un fallo.
- Las pruebas no miden con qué frecuencia un modelo real extrae bien. Eso es una cuestión de precisión sobre tus documentos, y la respuesta solo cambia qué tan útil es la sugerencia, nunca qué significa un aprobado. Algunos modelos rechazan una temperatura fija; si el tuyo lo hace, quita `temperature=0` en `extract_entity.py`.
- La verificación de `unverified` es una coincidencia exacta de texto. Un valor que el modelo reformuló o tradujo se manda a una persona, aunque fuera correcto. Es deliberado.

## Qué sigue

Aquí termina la pista. El mismo motor ahora tiene lógica anidada, composición, un paso de IA gobernado, tres resultados y un rastro de auditoría. Para ir más lejos, agrega instrucciones (cada una es un archivo de comando y una entrada en el registro) y conserva la regla que hizo que esto funcione: el modelo propone, el código simple verifica y el veredicto sigue siendo determinista.

## Córrelo de verdad

> Primero cámbialo de alcance: el ejemplo usa la organización `@reef`, que no es tuya. Cambia `namespace:` en `huitzo.yaml` por una organización tuya y ejecuta `huitzo pack sync` antes de publicar. El pack necesita almacenamiento de archivos y un modelo con salida estructurada en tu Hub. Consulta [Ejecuta en tu propio Hub](../../README.es.md#ejecuta-en-tu-propio-hub).

```bash
huitzo login
huitzo run @your-org/rule-engine-governed/seed-documents --args '{}'
huitzo run @your-org/rule-engine-governed/save-rule --args '{
  "rule": {"id": "letter-name-match",
   "steps": [
    {"id": "letters", "use": "get-field", "with": {"path": "letter"}, "input": {"records": "$documents"}},
    {"id": "found", "use": "extract-entity", "with": {"entity": "the full name of the account holder"},
     "input": {"values": "$letters.values"}},
    {"id": "clean", "use": "normalize-text", "input": {"values": "$found.values"}},
    {"id": "same", "use": "texts-equal", "input": {"values": "$clean.values"}}],
   "verdict": "$same.equal"}
}'
huitzo run @your-org/rule-engine-governed/run-ruleset --args '{"rule_ids": ["letter-name-match"]}'
huitzo run @your-org/rule-engine-governed/list-runs --args '{}'
```
