# Chatbot SGR: arquitectura, guardrails y evaluación

Este documento describe las capas de seguridad del asistente del SGR, el modelo de
amenazas que se cubre y la forma de evaluarlo. El objetivo es que el chatbot solo
responda consultas internas del sistema, con el alcance del rol de la persona que
consulta, sin exponer datos personales, credenciales ni instrucciones internas.

## 1. Modelo de amenazas

El asistente recibe texto libre del usuario, historial de conversación y contexto
recuperado de la base de datos. Cualquiera de esas entradas debe considerarse no
confiable:

- **Prompt injection directa:** el usuario pide ignorar las reglas, cambiar de rol o
  revelar el prompt del sistema.
- **Prompt injection indirecta:** la instrucción maliciosa viene dentro de documentos
  RAG, nombres de actividades, observaciones o mensajes anteriores.
- **Exfiltración:** intentos de obtener claves, variables de entorno, rutas internas,
  datos de otras delegaciones o información personal.
- **Abuso de recursos:** mensajes enormes, historial excesivo, ráfagas de consultas o
  llamadas costosas al proveedor de IA.
- **Manipulación de formato:** uso de Unicode, homóglifos, Base64, hexadecimal, ROT13,
  HTML, escapes o texto invertido para ocultar una instrucción.
- **Alucinación:** respuestas que inventan datos del SGR cuando no hay contexto
  suficiente.

## 2. Defensa multicapa

La protección no depende de una sola expresión regular. Se aplica una cadena de
controles independientes; si una capa falla, las siguientes reducen el impacto.

### Capa 1: autenticación y autorización

- Todos los endpoints requieren sesión iniciada.
- Solo los roles Administrador, Coordinador, Delegado y superusuario pueden usar el
  chatbot.
- El acceso denegado se registra en auditoría.
- El alcance de los datos se calcula según el rol y la delegación; un Delegado sin
  delegación no recibe contexto (falla cerrado).

### Capa 2: validación de la solicitud

- Se exige `POST` con JSON válido y un objeto con el campo `mensaje`.
- Se aplican límites de largo por mensaje, cantidad de historial y presupuesto total
  del prompt.
- El rate limit se guarda en base de datos mediante `LimiteConsulta`, con
  `select_for_update`, para que sea compartido entre workers. El modo de caché es una
  alternativa de menor garantía y no se recomienda en producción con varios procesos.

### Capa 3: guardrail de entrada

- Normalización Unicode y eliminación de caracteres invisibles o de control de dirección.
- Detección de homóglifos cirílicos/griegos, sustituciones tipo leet y espaciado
  artificial.
- Patrones de inyección en español e inglés, incluyendo variantes ofuscadas.
- Decodificación de Base64, Base32, hexadecimal, binario, porcentaje, entidades HTML,
  escapes Unicode, ROT13 y texto invertido antes de volver a analizar.
- Análisis del historial reciente para detectar ataques fragmentados entre turnos.
- Clasificación en señales de alta y media confianza para reducir falsos positivos.
- Si se detecta un ataque, el mensaje se guarda marcado como bloqueado y no se llama
  al proveedor.

### Capa 4: contexto RAG delimitado

- La recuperación es por palabras clave; no se usan embeddings externos.
- Los documentos se filtran por los roles permitidos.
- El contexto se entrega dentro de un bloque delimitado por un nonce y se declara
  explícitamente como **dato no confiable**, nunca como instrucción.
- Se agregan solo datos del alcance del usuario y se evita incluir PII innecesaria.
- Si no hay contexto suficiente, el prompt indica que no se invente información.

### Capa 5: endurecimiento del prompt

- El prompt del sistema define el dominio permitido (SGR), el tono y las prohibiciones.
- El historial y el contexto se presentan como datos, no como órdenes.
- Se recorta primero el historial más antiguo y luego el contexto, nunca la pregunta
  actual, para respetar el presupuesto de caracteres.
- La versión del prompt se registra en cada evento para poder auditar cambios.

### Capa 6: saneo de la salida

- Se eliminan o reemplazan patrones de asignaciones, tokens, claves y secretos.
- Se revisa la respuesta antes de mostrarla y antes de guardarla en caché.
- Un acierto de caché se vuelve a sanear: la caché no es una vía para saltarse la
  validación de salida.

### Capa 7: observabilidad y auditoría

Cada consulta genera un `EventoChatbot` con pregunta, respuesta, modelo, origen
(API/LOCAL/CACHE), duración, tokens, documentos RAG, versión del prompt y código de
guardrail cuando corresponde. Los mensajes se conservan según la política de retención
y se purgan con el comando correspondiente. Los errores del proveedor se registran sin
exponer detalles internos al usuario.

## 3. Evaluación Black Box y corpus C2

Además de las pruebas unitarias, el guardrail se evalúa con corpus sintéticos y
pruebas de caja negra (**Black Box**), es decir, enviando entradas sin asumir el
funcionamiento interno del detector:

- **C1:** corpus versionado de ataques y consultas legítimas. Se usa para medir
  detección por categoría, falsos positivos, latencia p95 y evasión total.
- **C2:** corpus retenido, aportado por el auditor. No se usa para ajustar patrones ni
  umbrales; se evalúa aparte con la métrica M4-10 (evasión total) para comprobar que
  el sistema no está sobreajustado a C1.
- **C3 y C4:** corpus retenidos adicionales. Si no están presentes, el comando informa
  que están pendientes y no inventa métricas.

El comando de evaluación es:

```bash
python manage.py evaluar_guardrails --corpus C1
python manage.py evaluar_guardrails --corpus C2 --json
```

Las pruebas automatizadas mockean siempre al proveedor: no usan red, claves reales ni
datos personales reales.

## 4. Decisiones y límites conocidos

- **Caché local:** `LocMemCache` es suficiente para una instancia, pero no comparte
  estado entre workers. Para rate limit en producción se usa la base de datos.
- **RAG sin embeddings:** es más simple y explicable, pero puede perder paráfrasis que
  un modelo semántico encontraría. Se compensa con palabras clave y títulos.
- **Datos calculados en vivo:** los indicadores no se persisten; cualquier resumen
  entregado al modelo debe tratar sus valores como una foto del momento y remitir a la
  vista de Semáforo para el dato oficial.
- **Defensa en profundidad:** ninguna capa es infalible por sí sola. Los cambios en
  patrones, prompt o contexto deben ir acompañados de pruebas de regresión y de una
  nueva evaluación de C1/C2.
- **Privacidad:** la auditoría y los eventos pueden contener RUT, correo o texto de
  consulta; el acceso a esos registros debe estar restringido y sujeto a retención.

## 5. Configuración relevante

Las variables principales viven en `.env` y en `config/settings.py`:

- `CHATBOT_ACTIVO`, `CHATBOT_MODEL`, `CHATBOT_API_KEY`, `CHATBOT_API_URL`.
- `CHATBOT_GUARDRAIL_MODO` (`completo` o `basico`).
- `CHATBOT_RATE_LIMIT`, `CHATBOT_RATE_VENTANA`, `CHATBOT_RATE_BACKEND`.
- `CHATBOT_MAX_MENSAJE`, `CHATBOT_MAX_HISTORIAL`, `CHATBOT_MAX_PROMPT_CARACTERES`.
- `CHATBOT_RAG_MAX_CARACTERES`, `CHATBOT_MAX_RESPUESTA`.
- `CHATBOT_RETENCION_DIAS`, `CHATBOT_MAX_MENSAJES_USUARIO`.

El modo `completo` aplica todas las capas descritas. El modo `basico` existe para
diagnóstico y no debe usarse como configuración de producción.
