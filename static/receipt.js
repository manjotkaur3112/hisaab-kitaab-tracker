(function () {
  var dataNode = document.getElementById('receipt-data');
  if (!dataNode) return;

  var data = JSON.parse(dataNode.textContent);
  var status = document.getElementById('receipt-status');
  var rtl = document.documentElement.dir === 'rtl';
  var width = 1000, margin = 56, contentWidth = width - margin * 2;
  var fontFamily = getComputedStyle(document.body).fontFamily;

  function setStatus(message) {
    status.textContent = message;
  }

  function wrap(text, maxWidth, font) {
    var words = String(text || '').split(/\s+/), lines = [], line = '';
    context.font = font;
    words.forEach(function (word) {
      var candidate = line ? line + ' ' + word : word;
      if (line && context.measureText(candidate).width > maxWidth) {
        lines.push(line);
        line = word;
      } else {
        line = candidate;
      }
    });
    if (line) lines.push(line);
    return lines;
  }

  function drawText(text, x, y, maxWidth, font, color, align) {
    var lines = wrap(text, maxWidth, font);
    context.font = font;
    context.fillStyle = color;
    context.textAlign = align;
    context.direction = rtl ? 'rtl' : 'ltr';
    lines.forEach(function (line, index) {
      context.fillText(line, x, y + index * 29, maxWidth);
    });
    return lines.length;
  }

  function fitText(text, x, y, maxWidth, fontSize, color, align) {
    var size = fontSize, font;
    do {
      font = '600 ' + size + 'px ' + fontFamily;
      context.font = font;
      size -= 1;
    } while (context.measureText(String(text || '')).width > maxWidth && size > 15);
    context.font = font;
    context.fillStyle = color;
    context.textAlign = align;
    context.direction = rtl ? 'rtl' : 'ltr';
    context.fillText(String(text || ''), x, y, maxWidth);
  }

  function drawTable(title, headers, rows, widths, totalRow, alignments) {
    var x = margin, rowY, rowHeight, rowLines, i, j;
    context.fillStyle = '#0f3b27';
    context.font = '700 25px ' + fontFamily;
    context.textAlign = rtl ? 'right' : 'left';
    context.direction = rtl ? 'rtl' : 'ltr';
    context.fillText(title, rtl ? width - margin : margin, cursor.y);
    cursor.y += 42;

    context.fillStyle = '#edf6ef';
    context.fillRect(margin, cursor.y, contentWidth, 52);
    for (i = 0; i < headers.length; i += 1) {
      var cellX = rtl ? width - x - widths[i] : x;
      var logicalAlign = alignments && alignments[i] === 'right' ? 'right' : 'left';
      var cellAlign = rtl ? (logicalAlign === 'right' ? 'left' : 'right') : logicalAlign;
      fitText(headers[i], cellAlign === 'right' ? cellX + widths[i] - 12 : cellX + 12,
        cursor.y + 33, widths[i] - 24, 17, '#0f3b27', cellAlign);
      x += widths[i];
    }
    cursor.y += 52;

    if (!rows.length) {
      context.fillStyle = '#fff';
      context.fillRect(margin, cursor.y, contentWidth, 58);
      fitText(data.noDataLabel, rtl ? width - margin - 14 : margin + 14,
        cursor.y + 36, contentWidth - 28, 17, '#5f7066', rtl ? 'right' : 'left');
      cursor.y += 58;
    } else {
      rows.forEach(function (row, rowIndex) {
        rowY = cursor.y;
        rowHeight = 56;
        for (i = 0; i < row.length; i += 1) {
          var font = '400 17px ' + fontFamily;
          rowLines = wrap(row[i], widths[i] - 24, font);
          rowHeight = Math.max(rowHeight, rowLines.length * 25 + 24);
        }
        context.fillStyle = rowIndex % 2 ? '#f8fbf8' : '#fff';
        context.fillRect(margin, rowY, contentWidth, rowHeight);
        x = margin;
        for (j = 0; j < row.length; j += 1) {
          cellX = rtl ? width - x - widths[j] : x;
          logicalAlign = alignments && alignments[j] === 'right' ? 'right' : 'left';
          cellAlign = rtl ? (logicalAlign === 'right' ? 'left' : 'right') : logicalAlign;
          drawText(row[j], cellAlign === 'right' ? cellX + widths[j] - 12 : cellX + 12,
            rowY + 27, widths[j] - 24, '400 17px ' + fontFamily, '#26392e', cellAlign);
          x += widths[j];
        }
        context.strokeStyle = '#dbe5da';
        context.beginPath();
        context.moveTo(margin, rowY + rowHeight);
        context.lineTo(width - margin, rowY + rowHeight);
        context.stroke();
        cursor.y += rowHeight;
      });
    }

    if (totalRow) {
      context.fillStyle = '#f2f7f2';
      context.fillRect(margin, cursor.y, contentWidth, 58);
      x = margin;
      totalRow.forEach(function (value, index) {
        var cellX = rtl ? width - x - widths[index] : x;
        var logicalAlign = alignments && alignments[index] === 'right' ? 'right' : 'left';
        var cellAlign = rtl ? (logicalAlign === 'right' ? 'left' : 'right') : logicalAlign;
        fitText(value, cellAlign === 'right' ? cellX + widths[index] - 12 : cellX + 12,
          cursor.y + 36, widths[index] - 24, 17, '#0f3b27', cellAlign);
        x += widths[index];
      });
      cursor.y += 58;
    }
    cursor.y += 32;
  }

  var context, canvas, cursor;

  async function makeReceiptBlob() {
    if (document.fonts && document.fonts.ready) await document.fonts.ready;

    canvas = document.createElement('canvas');
    context = canvas.getContext('2d');
    if (!context) throw new Error('Canvas is unavailable');

    var imageHeight = Math.max(1400, 900 + (data.entries.length + data.payments.length) * 160);
    canvas.width = width * 2;
    canvas.height = imageHeight * 2;
    context.scale(2, 2);
    context.fillStyle = '#f2f6f0';
    context.fillRect(0, 0, width, imageHeight);

    var headerLines = wrap(data.title, contentWidth - 40, '700 38px ' + fontFamily);
    var headerHeight = 190 + Math.max(0, headerLines.length - 1) * 44 + (data.settled ? 30 : 0);
    var headerGradient = context.createLinearGradient(0, 0, width, headerHeight);
    headerGradient.addColorStop(0, '#0f3b27');
    headerGradient.addColorStop(1, '#2f9e63');
    context.fillStyle = headerGradient;
    context.fillRect(0, 0, width, headerHeight);

    var anchorX = rtl ? width - margin : margin;
    var align = rtl ? 'right' : 'left';
    drawText(data.brand, anchorX, 52, contentWidth, '600 20px ' + fontFamily, '#d7efdf', align);
    var titleY = 108;
    drawText(data.title, anchorX, titleY, contentWidth, '700 38px ' + fontFamily, '#fff', align);
    if (data.settled) {
      drawText(data.settled, anchorX, headerHeight - 60, contentWidth,
        '600 17px ' + fontFamily, '#d7efdf', align);
    }
    fitText(data.owner + ' · ' + data.date, anchorX, headerHeight - 28, contentWidth,
      18, '#e1f1e5', align);

    cursor = { y: headerHeight + 34 };
    var workerMeta = [data.village, data.phone].filter(Boolean).join(' · ');
    var workerLines = drawText(data.worker, anchorX, cursor.y + 26, contentWidth,
      '700 27px ' + fontFamily, '#16261d', align);
    if (workerMeta) drawText(workerMeta, anchorX, cursor.y + 56 + (workerLines - 1) * 32,
      contentWidth, '400 18px ' + fontFamily, '#5f7066', align);
    cursor.y += (workerMeta ? 104 : 78) + (workerLines - 1) * 32;

    var entryRows = data.entries.map(function (entry) {
      return [entry.date, entry.crop, entry.quantity, entry.rate, entry.total];
    });
    drawTable(data.entriesLabel,
      [data.dateLabel, data.cropLabel, data.quantityLabel, data.rateLabel, data.totalLabel],
      entryRows, [142, 230, 178, 150, 188],
      [data.totalLabel, '', data.totalQty, '', data.earned],
      ['left', 'left', 'right', 'right', 'right']);

    var paymentRows = data.payments.map(function (payment) {
      return [payment.date, payment.item, payment.amount];
    });
    drawTable(data.paymentsLabel, [data.dateLabel, data.itemLabel, data.amountLabel],
      paymentRows, [170, 520, 198], [data.paidLabel, '', data.paid],
      ['left', 'left', 'right']);

    context.fillStyle = '#fff7df';
    context.strokeStyle = '#f1d89e';
    context.lineWidth = 2;
    context.beginPath();
    context.roundRect(margin, cursor.y, contentWidth, 100, 18);
    context.fill();
    context.stroke();
    var balanceX = rtl ? width - margin - 24 : margin + 24;
    var balanceAlign = rtl ? 'right' : 'left';
    fitText(data.balanceLabel, balanceX, cursor.y + 40, contentWidth - 48, 20, '#5d4106', balanceAlign);
    fitText(data.balance, balanceX, cursor.y + 78, contentWidth - 48, 31, '#0f3b27', balanceAlign);
    cursor.y += 140;

    context.fillStyle = '#5f7066';
    context.font = '400 15px ' + fontFamily;
    context.textAlign = 'center';
    context.direction = rtl ? 'rtl' : 'ltr';
    context.fillText(data.brand, width / 2, cursor.y);
    cursor.y += 42;

    return new Promise(function (resolve, reject) {
      canvas.toBlob(function (blob) {
        if (blob) resolve(blob);
        else reject(new Error('Could not create receipt image'));
      }, 'image/png');
    });
  }

  function filename() {
    var name = String(data.worker || 'worker').normalize('NFKD')
      .replace(/[\u0300-\u036f]/g, '').replace(/[^a-zA-Z0-9]+/g, '-')
      .replace(/^-|-$/g, '').toLowerCase();
    return 'hisaab-receipt-' + (name || 'worker') + '.png';
  }

  function download(blob) {
    var url = URL.createObjectURL(blob), link = document.createElement('a');
    link.href = url;
    link.download = filename();
    document.body.appendChild(link);
    link.click();
    link.remove();
    window.setTimeout(function () { URL.revokeObjectURL(url); }, 1000);
  }

  document.getElementById('download-receipt').addEventListener('click', async function () {
    try {
      this.disabled = true;
      download(await makeReceiptBlob());
      setStatus(data.downloadedMessage);
    } catch (error) {
      setStatus(data.imageFailedMessage);
      console.error('Receipt image generation failed:', error);
    } finally {
      this.disabled = false;
    }
  });

  document.getElementById('share-receipt').addEventListener('click', async function () {
    try {
      this.disabled = true;
      var blob = await makeReceiptBlob();
      if (window.File && navigator.share && navigator.canShare) {
        var file = new window.File([blob], filename(), { type: 'image/png' });
        if (navigator.canShare({ files: [file] })) {
          await navigator.share({ files: [file], title: data.title });
          setStatus(data.sharedMessage);
          return;
        }
      }
      download(blob);
      setStatus(data.shareUnavailableMessage);
    } catch (error) {
      if (error.name !== 'AbortError') {
        setStatus(data.imageFailedMessage);
        console.error('Receipt image sharing failed:', error);
      }
    } finally {
      this.disabled = false;
    }
  });
})();
