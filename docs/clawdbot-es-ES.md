# OpenClaw 2026.12.13 — Guía de actualización, copias, restauración y vuelta a la versión anterior

Requiere Olares 1.12.8 o posterior. Si usas 1.12.7, actualiza primero Olares para recibir esta versión.

**Los datos originales se conservan aunque falle la migración.** La nueva versión usa una copia independiente. Las conversaciones nuevas y los cambios no se sincronizan con la versión anterior. Si eliminas los datos de la aplicación al desinstalarla, puedes perder ambas copias.

**Antes de actualizar**
Abre `Data/clawdbot/` en Archivos. Todas las rutas siguientes parten de esa carpeta. Haz una copia de seguridad de todos los datos de la aplicación fuera de ella. Guarda de forma segura los ajustes y el instalador anterior. Deja espacio para ambas copias. Actualiza primero la instalación principal y después los clones de uno en uno. Para cada clon, usa la carpeta con su propio identificador dentro de `Data/`.

**Tras el primer inicio**
La aplicación accede a `config/` en modo de solo lectura. Copia a `agent/live/` las conversaciones, la memoria, los archivos de trabajo, las credenciales, las tareas programadas y las habilidades personalizadas compatibles del perfil predeterminado. Si el nuevo perfil ya existe, se omite la importación. Los canales y tareas compatibles mantienen su estado y pueden reanudarse de inmediato. Revisa las conversaciones antiguas, los elementos en pausa y los conflictos. Envía un mensaje de prueba con `default-chat`.

**Si la migración parece incompleta**
Abre `migration/result.json` y consulta `status`.

- `VERIFYING` indica que la comprobación sigue en curso. Vuelve a consultar el informe más tarde. `IMPORTED` confirma la importación. `historyStatus` = `NO_DATABASE` significa que no había una base de datos de historial. Los demás datos se pueden migrar.
- Si aparece `REJECTED`, conserva los originales y consulta `reason`. Libera espacio si es necesario. Si superas los límites, haz una copia externa antes de sacar temporalmente los archivos grandes o sobrantes del espacio de trabajo. Deja margen para los metadatos dentro del límite de 1 GiB y 20 000 entradas. Tras corregir la causa, detén la aplicación, vuelve a iniciarla y consulta el informe. Al iniciar, la aplicación comprueba el espacio libre y la integridad de la base de datos. Si rechaza la copia durante la validación, conserva `agent/rejected/` sin cambios.
- Si hay un error de base de datos, el informe sigue sin aparecer, ves `FRESH` pese a tener datos antiguos o falla el segundo intento, mantén la aplicación instalada y conserva la base de datos y sus registros. Envía al responsable solo el estado y el motivo. Nunca compartas claves ni copias de seguridad.

**Volver a la versión anterior de la aplicación**
Si tienes clones, conserva la instalación principal y todos los clones. Pide al responsable un paquete de recuperación que mantenga sus identificadores sin desinstalarlos. Esta actualización no lo incluye. No vuelvas a crear los clones.

Sigue estos pasos solo si tienes una instalación independiente sin clones.

1. Haz una copia de los datos nuevos y los ajustes. Comprueba que tienes un instalador de la versión anterior que funciona.
2. Al desinstalar, elige conservar los datos de la aplicación. Cancela si no puedes confirmar que se conservarán.
3. Reinstala el paquete anterior, recupera los ajustes si es necesario y abre una conversación antigua para comprobarla. Los cambios de la nueva versión se mantienen aparte.

**Otros cambios**
Abre **OpenClaw CLI** en el escritorio de Olares. Este terminal privado ejecuta Bash en el contenedor de la aplicación y permite cambiar ajustes, leer credenciales e instalar complementos. Ejecuta solo comandos de confianza. Para chatear, abre OpenClaw. Revisa los enlaces antiguos del terminal, las direcciones de la API, la autenticación y los scripts. Las herramientas se ejecutan por SSH sin permisos de root en `sandbox/`. El acceso a Home y External es opcional.

Revisa la vinculación de WhatsApp y los ajustes de Slack y Feishu. Se conservan `node/`, `brew/` y `docker/`. No se importan las herramientas, las imágenes ni los volúmenes. Solo se incluyen los clientes de Docker, Buildx y Compose, sin motor integrado ni montaje del socket del equipo anfitrión.

**Operaciones opcionales que mantienen la nueva versión**
En Archivos, crea un archivo de texto sin formato y sin la extensión `.txt`. Haz una sola solicitud por reinicio y comprueba el resultado.

- **Exportar el perfil nuevo.** Escribe `backup` en `migration/backup`. Reinicia y comprueba que `migration/backup.json` indique `BACKED_UP`. Guarda una copia segura del ZIP indicado en `archive` fuera de la aplicación. Contiene credenciales. No incluye el entorno aislado, las claves de identidad SSH ni los ajustes de la aplicación. Conserva también la copia de seguridad completa. Puedes exportar hasta 19 999 archivos normales con un tamaño total máximo de 1 GiB.
- **Restaurar el ZIP en la misma instalación.** Deja el ZIP original en `migration/` y conserva el registro de esa exportación. Sustituye `HASH` tanto en el nombre `migration/restore-HASH` como en el contenido `restore HASH` por el valor completo de `sha256` de `migration/backup.json`. Reinicia y busca `RESTORED` y un nuevo identificador `operation` en `migration/restore.json`. Cada restauración necesita espacio para otra copia del perfil anterior dentro de `agent/`. El nombre de la carpeta figura en `saved`.
- **Deshacer la importación y empezar con un perfil vacío.** Haz primero una copia de seguridad. Sustituye `ID` en el nombre `migration/rollback-ID` y en el contenido `rollback ID` por el valor completo de `id` de `migration/result.json` tras la importación correcta. Reinicia y comprueba que el informe indique `ROLLED_BACK`. El perfil importado se conserva en `agent/rolled-back/`.

Si la solicitud es incorrecta, duplicada o incompatible, consulta `migration/request-error.json`. Los archivos rechazados pasan a llamarse `rejected-…`. Corrige el problema y envía una sola solicitud nueva. Si el cambio se interrumpe, conserva todos los archivos y reinicia para continuar.

Después de deshacer una importación puedes restaurar el ZIP de esa misma importación en la misma instalación. `saved` identifica el perfil vacío con sus cambios posteriores y `retained` el perfil importado que se conservó. Comprueba que `operation` sea nuevo.

`review` incluye canales, tareas y habilidades. `index` indica la posición desde 1 en `.migration-review/index.json` dentro del ZIP. No compartas el ZIP ni la configuración privada.
