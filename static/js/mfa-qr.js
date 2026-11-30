/* Draws the two-step sign-in QR code from data-otpauth (needs qrcode.js, loaded first). */
(function () {
    var SVG = 'http://www.w3.org/2000/svg';
    document.querySelectorAll('[data-otpauth]').forEach(function (box) {
        if (typeof qrcode !== 'function') return;
        var qr = qrcode(0, 'M');
        qr.addData(box.getAttribute('data-otpauth'));
        qr.make();
        var n = qr.getModuleCount();
        var svg = document.createElementNS(SVG, 'svg');
        svg.setAttribute('viewBox', '0 0 ' + n + ' ' + n);
        svg.setAttribute('shape-rendering', 'crispEdges');
        svg.setAttribute('role', 'img');
        svg.setAttribute('aria-label', box.getAttribute('data-label') || 'QR code');
        var d = '';
        for (var r = 0; r < n; r++) {
            for (var c = 0; c < n; c++) {
                if (qr.isDark(r, c)) d += 'M' + c + ' ' + r + 'h1v1h-1z';
            }
        }
        var path = document.createElementNS(SVG, 'path');
        path.setAttribute('d', d);
        path.setAttribute('fill', '#000');
        svg.appendChild(path);
        box.appendChild(svg);
    });
})();
