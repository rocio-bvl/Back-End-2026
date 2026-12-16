/*
 * Validaciones al escribir (SGR). Repiten en el navegador lo que el servidor revisa al guardar
 * (UsuarioApp/funciones.py: limpiar_rut, validar_rut y normalizar_telefono): así el error se ve antes de enviar.
 *  - <input data-rut>: RUT chileno con dígito verificador por módulo 11. Al salir del campo queda 22.043.402-8.
 *  - <input data-telefono>: teléfono chileno de 9 dígitos, con o sin +56. Al salir queda +56 9 1234 5678.
 *  - data-rut="solo-aviso" (login): marca el error, pero no impide enviar, por si una cuenta antigua no usa RUT.
 * Un campo vacío no se marca: si es obligatorio, lo dice el servidor.
 *  - <input type=file name=imagen> (fotografía de evidencia): una foto de celular suele pesar 5 a 12 MB. Antes de
 *    enviarla, el navegador la reduce a 1920 px por lado en JPG (queda en torno a 0,5 a 1,5 MB). El servidor sigue
 *    revisando el límite de 5 MB: si el navegador no puede reducirla, se envía la original y el servidor la rechaza.
 */
(function () {
    'use strict';

    // Paso 1: limpiar el RUT (sin puntos, espacios ni guion)
    function limpiarRut(rut) {
        return (rut || '').replace(/[.\s-]/g, '').toUpperCase();
    }

    // Pasos 2 a 7: separar el dígito verificador, multiplicar por 2..7 de derecha a izquierda, sumar y módulo 11
    function digitoVerificador(numero) {
        var suma = 0;
        var multiplicador = 2;
        for (var i = numero.length - 1; i >= 0; i--) {
            suma += parseInt(numero.charAt(i), 10) * multiplicador;
            multiplicador = multiplicador === 7 ? 2 : multiplicador + 1;
        }
        var resultado = 11 - (suma % 11);
        if (resultado === 11) { return '0'; }
        if (resultado === 10) { return 'K'; }
        return String(resultado);
    }

    function rutValido(rut) {
        var limpio = limpiarRut(rut);
        if (limpio.length < 2) { return false; }
        var numero = limpio.slice(0, -1);
        var dv = limpio.slice(-1);
        return /^\d+$/.test(numero) && digitoVerificador(numero) === dv;
    }

    // 22043402-8 -> 22.043.402-8
    function formatearRut(rut) {
        var limpio = limpiarRut(rut);
        var numero = limpio.slice(0, -1).replace(/\B(?=(\d{3})+(?!\d))/g, '.');
        return numero + '-' + limpio.slice(-1);
    }

    // Teléfono: 9 dígitos que no parten en 0 ni 1; acepta el prefijo 56. Devuelve null si no es válido
    function normalizarTelefono(telefono) {
        var digitos = (telefono || '').replace(/\D/g, '');
        if (digitos.length === 11 && digitos.indexOf('56') === 0) { digitos = digitos.slice(2); }
        if (digitos.length !== 9 || '01'.indexOf(digitos.charAt(0)) !== -1) { return null; }
        return '+56 ' + digitos.charAt(0) + ' ' + digitos.slice(1, 5) + ' ' + digitos.slice(5);
    }

    // Mensaje de error propio, junto al campo (Bootstrap lo muestra cuando el campo tiene is-invalid)
    function marcar(campo, mensaje) {
        var aviso = campo.parentNode.querySelector('.aviso-validacion');
        if (!mensaje) {
            campo.classList.remove('is-invalid');
            if (aviso) { aviso.remove(); }
            return true;
        }
        if (!aviso) {
            aviso = document.createElement('div');
            aviso.className = 'invalid-feedback aviso-validacion';
            campo.insertAdjacentElement('afterend', aviso);
        }
        aviso.textContent = mensaje;
        campo.classList.add('is-invalid');
        return false;
    }

    function revisarRut(campo) {
        var valor = campo.value.trim();
        if (!valor) { return marcar(campo, ''); }
        if (!rutValido(valor)) {
            return marcar(campo, 'RUT no válido: el dígito verificador no corresponde al número.');
        }
        campo.value = formatearRut(valor);
        return marcar(campo, '');
    }

    function revisarTelefono(campo) {
        var valor = campo.value.trim();
        if (!valor) { return marcar(campo, ''); }
        var telefono = normalizarTelefono(valor);
        if (telefono === null) {
            return marcar(campo, 'Escriba un teléfono chileno de 9 dígitos, por ejemplo 9 1234 5678 o +56 51 220 6600.');
        }
        campo.value = telefono;
        return marcar(campo, '');
    }

    // Solo campos de texto (no casillas ni opciones que lleven un dato data-*)
    var CAMPOS_RUT = 'input[data-rut]:not([type=radio]):not([type=checkbox]):not([type=hidden])';
    var CAMPOS_TELEFONO = 'input[data-telefono]:not([type=radio]):not([type=checkbox]):not([type=hidden])';

    function conectar(raiz) {
        raiz.querySelectorAll(CAMPOS_RUT).forEach(function (campo) {
            campo.addEventListener('blur', function () { revisarRut(campo); });
            campo.addEventListener('input', function () { if (!campo.value) { marcar(campo, ''); } });
        });
        raiz.querySelectorAll(CAMPOS_TELEFONO).forEach(function (campo) {
            campo.addEventListener('blur', function () { revisarTelefono(campo); });
            campo.addEventListener('input', function () { if (!campo.value) { marcar(campo, ''); } });
        });
        // No se envía un formulario con un RUT o teléfono mal escrito: se marca y se lleva el cursor al campo
        raiz.querySelectorAll('form').forEach(function (formulario) {
            formulario.addEventListener('submit', function (evento) {
                var malos = [];
                formulario.querySelectorAll(CAMPOS_RUT).forEach(function (c) {
                    if (!revisarRut(c) && c.dataset.rut !== 'solo-aviso') { malos.push(c); }
                });
                formulario.querySelectorAll(CAMPOS_TELEFONO).forEach(function (c) { if (!revisarTelefono(c)) { malos.push(c); } });
                if (malos.length) {
                    evento.preventDefault();
                    evento.stopImmediatePropagation();
                    malos[0].focus();
                }
            });
        });
    }

    // ---- Fotografía de evidencia: se reduce en el navegador antes de enviarla ----
    var FOTO_LADO_MAXIMO = 1920;          // px del lado mayor
    var FOTO_CALIDAD = 0.82;              // calidad JPG
    var FOTO_SIN_REDUCIR = 1.5 * 1024 * 1024;  // bajo este peso la foto se envía tal cual
    var CAMPOS_FOTO = 'input[type=file][name=imagen]';

    function megas(bytes) { return (bytes / 1024 / 1024).toFixed(1).replace('.', ',') + ' MB'; }

    function avisoFoto(campo, texto, error) {
        var aviso = campo.parentNode.querySelector('.aviso-foto');
        if (!aviso) {
            aviso = document.createElement('div');
            aviso.className = 'aviso-foto small mt-1';
            campo.insertAdjacentElement('afterend', aviso);
        }
        aviso.className = 'aviso-foto small mt-1 ' + (error ? 'text-danger' : 'text-muted');
        aviso.textContent = texto;
    }

    function reducirFoto(archivo) {
        return new Promise(function (resolver, rechazar) {
            var url = URL.createObjectURL(archivo);
            var imagen = new Image();
            imagen.onload = function () {
                URL.revokeObjectURL(url);
                var escala = Math.min(1, FOTO_LADO_MAXIMO / Math.max(imagen.naturalWidth, imagen.naturalHeight));
                var lienzo = document.createElement('canvas');
                lienzo.width = Math.round(imagen.naturalWidth * escala);
                lienzo.height = Math.round(imagen.naturalHeight * escala);
                var dibujo = lienzo.getContext('2d');
                dibujo.fillStyle = '#fff';  // un PNG transparente no queda con fondo negro
                dibujo.fillRect(0, 0, lienzo.width, lienzo.height);
                dibujo.drawImage(imagen, 0, 0, lienzo.width, lienzo.height);
                lienzo.toBlob(function (blob) {
                    if (!blob) { rechazar(); return; }
                    var nombre = (archivo.name || 'foto').replace(/\.[^.]*$/, '') + '.jpg';
                    resolver(new File([blob], nombre, { type: 'image/jpeg', lastModified: Date.now() }));
                }, 'image/jpeg', FOTO_CALIDAD);
            };
            imagen.onerror = function () { URL.revokeObjectURL(url); rechazar(); };
            imagen.src = url;
        });
    }

    function conectarFotos(raiz) {
        raiz.querySelectorAll(CAMPOS_FOTO).forEach(function (campo) {
            var pendiente = null;  // reducción en curso: el formulario espera a que termine
            campo.addEventListener('change', function () {
                var archivo = campo.files && campo.files[0];
                var previo = campo.parentNode.querySelector('.aviso-foto');
                if (previo) { previo.textContent = ''; }
                if (!archivo || archivo.size <= FOTO_SIN_REDUCIR || !/^image\/(jpeg|png)$/.test(archivo.type) ||
                    typeof DataTransfer === 'undefined') { return; }
                avisoFoto(campo, 'Reduciendo la fotografía…');
                pendiente = reducirFoto(archivo).then(function (reducida) {
                    if (reducida.size < archivo.size) {
                        var lista = new DataTransfer();
                        lista.items.add(reducida);
                        campo.files = lista.files;
                        avisoFoto(campo, 'Fotografía reducida de ' + megas(archivo.size) + ' a ' + megas(reducida.size) + '.');
                    } else {
                        avisoFoto(campo, '');
                    }
                }).catch(function () {
                    avisoFoto(campo, 'No se pudo reducir la fotografía. Si pesa más de 5 MB, el sistema no la aceptará.', true);
                }).then(function () { pendiente = null; });
            });
            if (campo.form) {
                campo.form.addEventListener('submit', function (evento) {
                    if (!pendiente) { return; }
                    evento.preventDefault();
                    var formulario = campo.form, boton = evento.submitter;
                    pendiente.then(function () {
                        if (boton && formulario.requestSubmit) { formulario.requestSubmit(boton); } else { formulario.submit(); }
                    });
                });
            }
        });
    }

    window.SGR = { limpiarRut: limpiarRut, rutValido: rutValido, formatearRut: formatearRut,
                   normalizarTelefono: normalizarTelefono };
    document.addEventListener('DOMContentLoaded', function () { conectar(document); conectarFotos(document); });
})();
