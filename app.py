import hmac
import io
import re
import time

import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="Cancelar pedidos VTEX", page_icon="🛑", layout="centered")


def check_password():
    """Bloquea toda la app hasta que se ingrese la contraseña correcta.

    La contraseña se define en secrets con el nombre APP_PASSWORD.
    Si no está definida, la app NO se abre (es lo más seguro).
    """
    esperada = st.secrets.get("APP_PASSWORD", "")
    if not esperada:
        st.error("Falta configurar APP_PASSWORD en los secrets. La app está bloqueada.")
        st.stop()

    if st.session_state.get("autenticado"):
        return

    st.title("Acceso restringido")
    with st.form("login"):
        clave = st.text_input("Contraseña", type="password")
        entrar = st.form_submit_button("Entrar")

    if entrar:
        if hmac.compare_digest(clave.encode(), str(esperada).encode()):
            st.session_state["autenticado"] = True
            st.rerun()
        else:
            time.sleep(1)  # frena intentos repetidos
            st.error("Contraseña incorrecta")
    st.stop()


check_password()

st.title("Cancelar pedidos VTEX")
st.caption("Sube un Excel con los ID de pedido en la primera columna y cancélalos en lote.")
if st.sidebar.button("Cerrar sesión"):
    st.session_state["autenticado"] = False
    st.rerun()

ACCOUNT = st.secrets.get("VTEX_ACCOUNT", "pepeganga")


def get_credentials():
    """Usa st.secrets si existen; si no, las pide en la barra lateral."""
    key = str(st.secrets.get("VTEX_APPKEY", "")).strip()
    token = str(st.secrets.get("VTEX_APPTOKEN", "")).strip()
    if key and token:
        st.sidebar.success("Credenciales cargadas desde secrets")
        return key, token
    st.sidebar.header("Credenciales VTEX")
    key = st.sidebar.text_input("AppKey", type="password").strip()
    token = st.sidebar.text_input("AppToken", type="password").strip()
    return key, token


def leer_tabla(archivo):
    """Lee el archivo subido probando varios lectores, del más al menos estricto."""
    if archivo.name.lower().endswith(".csv"):
        archivo.seek(0)
        texto = archivo.read().decode("utf-8-sig", errors="replace")
        lineas = texto.splitlines()
        primera = lineas[0] if lineas else ""
        # Separador: el más frecuente en la primera línea; si no hay, una sola columna
        sep = max((";", ",", "\t", "|"), key=primera.count)
        if primera.count(sep) == 0:
            sep = "\t"
        return pd.read_csv(io.StringIO(texto), header=None, dtype=str, sep=sep, engine="python")

    ultimo_error = None
    for motor in ("openpyxl", "calamine"):
        try:
            archivo.seek(0)
            df = pd.read_excel(archivo, header=None, dtype=str, engine=motor)
            if not df.empty:
                return df
        except Exception as e:  # el siguiente lector puede abrirlo
            ultimo_error = e
    raise ValueError(f"No se pudo leer el archivo: {ultimo_error}")


# ID de pedido VTEX, por ejemplo 1679595415205-01
PATRON_ID = re.compile(r"^[A-Za-z0-9]+-\d{1,3}$")


def leer_pedidos(archivo):
    """Busca la columna que contiene los ID de pedido, sin importar cuál sea."""
    df = leer_tabla(archivo).dropna(how="all")

    mejor_col, mejor_n = None, 0
    for col in df.columns:
        valores = df[col].dropna().astype(str).str.strip()
        n = int(valores.map(lambda v: bool(PATRON_ID.match(v))).sum())
        if n > mejor_n:
            mejor_col, mejor_n = col, n

    if mejor_col is not None:
        valores = df[mejor_col].dropna().astype(str).str.strip()
        ids = [v for v in valores if PATRON_ID.match(v)]
    else:
        # Ninguna columna parece tener ID de VTEX: se usa la primera, sin encabezado
        ids = [x.strip() for x in df.iloc[:, 0].dropna().astype(str) if x.strip()]
        if ids and not any(c.isdigit() for c in ids[0]):
            ids = ids[1:]
    return list(dict.fromkeys(ids))  # sin duplicados, conserva el orden


def cancelar(order_id, key, token):
    url = f"https://{ACCOUNT}.vtexcommercestable.com.br/api/oms/pvt/orders/{order_id}/cancel"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "X-VTEX-API-AppKey": key,
        "X-VTEX-API-AppToken": token,
    }
    try:
        r = requests.post(url, headers=headers, timeout=30)
        return {"pedido": order_id, "ok": r.status_code in (200, 201, 204),
                "status": r.status_code, "respuesta": r.text[:300]}
    except requests.RequestException as e:
        return {"pedido": order_id, "ok": False, "status": None, "respuesta": str(e)}


app_key, app_token = get_credentials()
archivo = st.file_uploader("Archivo de pedidos", type=["xlsx", "xls", "csv"])

if archivo:
    try:
        pedidos = leer_pedidos(archivo)
    except Exception:
        st.error(
            "No pude leer ese archivo. Ábrelo en Excel, elige Archivo → Guardar como → "
            "Libro de Excel (.xlsx) (o CSV) con otro nombre y vuelve a subirlo. "
            "Verifica que tenga datos en la primera hoja."
        )
        st.stop()

    if not pedidos:
        st.warning("No encontré ID de pedido en el archivo (se esperan valores como 1679595415205-01).")
        st.stop()

    st.write(f"**{len(pedidos)} pedidos** encontrados (sin duplicados).")
    st.dataframe(pd.DataFrame({"pedido": pedidos}), height=200, use_container_width=True)

    if not (app_key and app_token):
        st.warning("Ingresa AppKey y AppToken en la barra lateral.")
    else:
        st.error("Cancelar un pedido NO se puede deshacer.")
        confirmo = st.checkbox(f"Confirmo que quiero cancelar estos {len(pedidos)} pedidos")
        if st.button("Cancelar pedidos", type="primary", disabled=not (confirmo and pedidos)):
            barra = st.progress(0.0)
            estado = st.empty()
            resultados = []
            for i, p in enumerate(pedidos, 1):
                resultados.append(cancelar(p, app_key, app_token))
                barra.progress(i / len(pedidos))
                estado.text(f"Procesando {i}/{len(pedidos)}: {p}")
                time.sleep(0.2)
            estado.empty()

            rep = pd.DataFrame(resultados)
            st.success(f"Exitosos: {int(rep['ok'].sum())} | Con error: {int((~rep['ok']).sum())}")
            st.dataframe(rep, use_container_width=True)

            from io import BytesIO
            buf = BytesIO()
            rep.to_excel(buf, index=False)
            st.download_button("Descargar reporte (Excel)", buf.getvalue(),
                               file_name="resultado_cancelaciones.xlsx",
                               mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")