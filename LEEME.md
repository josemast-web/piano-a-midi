# Piano a MIDI

Esta carpeta contiene dos programas con acceso directo.

## Convertir a MIDI

Convierte grabaciones de piano en archivos MIDI. Acepta MP3, WAV, FLAC, M4A, AAC, OGG, OPUS, WMA, AIFF y el audio de vídeos MP4, MOV, MKV y WEBM. La ventana se abre siempre maximizada.

1. Arrastra los archivos (o una carpeta) a la ventana, o pulsa **Agregar audios…**. También puedes soltarlos sobre el acceso directo.
2. Elige el **tipo de audio**:
   - **Piano solo**: transcribe directamente con Transkun.
   - **Canción: quitar la voz** (recomendado para canciones): separa la voz con Demucs `htdemucs_6s`, la resta de la grabación y transcribe todo lo demás con Transkun. Así la voz no tapa las notas del piano, y el piano se conserva aunque suene flojo en la mezcla. Tarda el doble que «Piano solo».
   - **Canción: solo el piano separado**: separa el piano con Demucs y transcribe solo esa pista. Da un MIDI más limpio, pero pierde notas cuando el piano suena flojo o mezclado con guitarras.

   En los dos modos de canción puedes activar **Calidad alta**, que separa dos veces y promedia (la separación tarda el doble), y **Guardar también el piano separado**, que deja un WAV `nombre (piano).wav` junto al MIDI.
3. Elige dónde guardar: **junto a cada audio** o en **una carpeta**. Si ya existe un MIDI con el mismo nombre, se crea `nombre (2).mid`, salvo que actives **Reemplazar**.
4. Pulsa **Convertir**. Los archivos se convierten uno tras otro. La barra muestra el progreso de toda la cola y el tiempo restante estimado. **Cancelar** detiene el archivo en curso y los que esperan.

### Desde enlaces de YouTube o Instagram

Pega uno o varios enlaces en el campo **Enlaces** y pulsa **Descargar y convertir** (o Intro). Pueden ir uno por línea o separados por espacios o comas, y puedes pegarlos dentro de un texto: solo se usan los enlaces. **Mayús+Intro** añade una línea. Si el campo está vacío, usa los enlaces que tengas copiados. Se procesan en el orden en que los pegaste: cada uno se descarga y se convierte antes de pasar al siguiente, y si uno falla, sigue con los demás. El programa descarga el audio en MP3 (320 kbps), lo convierte a MIDI con las opciones elegidas y guarda los dos archivos en tu carpeta **Descargas**, sin importar la opción «Guardar en». Puedes pegar más enlaces mientras trabaja: se agregan al final de la cola. Para bajar solo una parte, marca **Descarga avanzada** y escribe **desde** y **hasta** en minuto:segundo (por ejemplo `1:30` hasta `3:05`, o solo segundos como `90`). Si dejas uno vacío, la descarga empieza al inicio o llega hasta el final. Si pegas varios enlaces a la vez, el tramo se aplica a todos. Solo se descarga ese tramo, y los archivos llevan el tramo en el nombre, por ejemplo `Canción (1m30s-3m05s).mp3`. La descarga usa [yt-dlp](https://github.com/yt-dlp/yt-dlp). Instagram puede negarse a descargar perfiles privados o contenido que pide iniciar sesión.

Haz doble clic en un archivo terminado para abrirlo en el reproductor. Si un archivo falló, el doble clic muestra el error. **Mostrar en la carpeta** abre el Explorador con el MIDI seleccionado.

## Reproductor MIDI

Muestra el MIDI como notas que caen sobre un teclado de 88 teclas y lo reproduce con el sintetizador MIDI de Windows. La ventana es oscura para que las notas resalten, y el color de cada nota es más intenso cuanto más fuerte se toca.

Abre un MIDI con el botón de abrir, arrastrándolo a la ventana o soltándolo sobre el acceso directo. La pantalla de inicio y el botón del reloj muestran los últimos archivos abiertos.

Todo el reproductor usa **cifrado americano** (C D E F G A B). Las notas se escriben con sostenidos o con bemoles según la tonalidad de la canción (en Eb verás Bb y Ab, no A# y G#).

- **Barra guía** (encima de las notas):
  - **Acorde**: el acorde que suena (Cm9, Fmaj7, Ab/C…) y sus notas desde la fundamental. Se deduce de las notas del MIDI, así que en pasajes ambiguos puede dar otro nombre válido para las mismas notas.
  - **Mano derecha**: la nota más aguda de la mano derecha (desde el Do central) que suena ahora, con su octava (C4 es el Do central), y a su lado las ocho notas que siguen. Si ya no suena, se queda atenuada hasta la siguiente.
  - **Compás**: el compás actual, la tonalidad, el tempo y el tipo de compás.
- **Nombres de las notas**: cada tecla lleva su letra (las C también la octava), y las notas que caen llevan su nombre al pie cuando caben. El botón **Notas** los muestra u oculta.
- **Compases**: unas líneas con su número marcan el inicio de cada compás, y otras más tenues marcan cada tiempo. Los MIDI del convertidor no guardan el tempo real, así que el reproductor lo deduce del ritmo de las notas. Si la canción cambia mucho de tempo, el compás puede desplazarse un tiempo.
- **Repetir por compases**: el botón **Compases** repite el compás actual o 2, 4 u 8 compases desde él. **Mayús+A** y **Mayús+B** repiten desde o hasta el compás actual, y **C** abre una ventana para escribir desde qué compás hasta cuál repetir, o para ir a un compás. Los compases que se repiten se ven en ámbar en la barra de tiempo. Para dejar de repetir, usa **Quitar la repetición** en el mismo botón, o **Esc**.
- **Barra de tiempo**: además del avance, dibuja dónde hay más notas, para encontrar los pasajes de un vistazo. Haz clic o arrastra para moverte; al pasar el ratón ves el minuto exacto.
- **Pedal**: la franja violeta del borde izquierdo marca cuándo está pisado el pedal de resonancia. Las notas que el pedal sostiene después de soltar la tecla siguen con una cola fina y tenue.
- **Original**: reproduce la grabación de la que salió el MIDI a la vez que las notas, para comparar. Busca un audio con el mismo nombre junto al MIDI (lo que deja el convertidor). Si no lo encuentra, el botón te deja elegirlo. Tiene su propio volumen: baja el del MIDI para oír solo la grabación. Solo suena a velocidad 1×.
- **Manos**: colorea en azul las notas bajo el Do central (mano izquierda) y en verde las demás (mano derecha).
- **Velocidad** de 0,25× a 2×. Haz clic en el valor para volver a 1×.
- **Tono**: sube o baja la canción hasta 12 semitonos (**Re Pág** / **Av Pág**). Cambian el sonido, las notas, los acordes y la tonalidad; la batería no. Haz clic en el valor para volver al tono original. La grabación original solo suena en el tono original.
- **Zoom**: cuántos segundos de música se ven antes de que suenen, de 1,5 a 12 s.
- **Volumen del MIDI**, con botón para silenciar.
- **Pantalla completa** con F11.

La primera vez que abres el reproductor se explica para qué sirve cada botón; se puede volver a ver desde **F1**.

Los botones muestran su atajo al dejar el ratón encima. **F1** muestra todos:

| Tecla | Acción |
|---|---|
| Espacio | Reproducir / pausar |
| ← / → | Retroceder / avanzar 5 s (con Mayús, 1 s) |
| Inicio | Volver al principio (o al de la repetición) |
| ↑ / ↓ | Más / menos velocidad |
| Re Pág / Av Pág | Subir / bajar el tono un semitono |
| Rueda del ratón, + / − | Acercar / alejar las notas |
| Mayús + A / B | Repetir desde / hasta el compás actual |
| C | Elegir los compases que se repiten |
| N | Mostrar u ocultar el nombre de las notas |
| Esc | Quitar la repetición o salir de pantalla completa |
| M | Colorear las manos |
| O | Escuchar la grabación original |
| F11 | Pantalla completa |
| Ctrl+O | Abrir MIDI |
| F1 o ? | Mostrar los atajos |

El reproductor recuerda los dos volúmenes, el zoom, el color de las manos, si se ven los nombres de las notas, si la grabación original estaba activada y los archivos recientes.

## Instalación local

Los programas usan una copia de Python 3.11 y su entorno `.venv` en esta carpeta, con PyTorch para CPU. Reutilizan el FFmpeg instalado y el sintetizador MIDI del sistema. Los pesos de Demucs quedan en `.models` y el modelo oficial de Transkun viene en el paquete. Los archivos se procesan en este equipo.

Las preferencias de cada programa se guardan en `.ajustes-convertidor.json` y `.ajustes-reproductor.json`.

Las versiones de las dependencias están fijadas en `uv.lock`. El código está en `piano_midi/`:

- `converter_app.py` y `conversion.py`: el convertidor y su proceso de conversión.
- `player_app.py`, `widgets.py`, `midi.py`, `roll.py` y `audio.py`: el reproductor, sus controles, la reproducción MIDI, el piano roll y la grabación original.
- `ui.py` y `settings.py`: el estilo, arrastrar archivos y las preferencias comunes.

Si hace falta volver a descargar los pesos de Demucs, abre PowerShell en esta carpeta y usa este comando.

```powershell
& '.\.venv\Scripts\python.exe' -B -m piano_midi.conversion --prepare
```
