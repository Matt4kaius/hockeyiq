/** Shared browser PDF output runs without a network connection. */
const toPdfText = value => value.trim().replaceAll('‑','-').replaceAll('→','>').replaceAll('↗','');
const lines = (doc,value,width) => doc.splitTextToSize(toPdfText(value) || ' ',width);

export function downloadPrint(section, filename, landscape) {
  const {jsPDF}=window.jspdf;
  const doc=new jsPDF({orientation:landscape?'landscape':'portrait',unit:'pt',format:'letter',putOnlyUsedFonts:true});
  const width=doc.internal.pageSize.getWidth(), height=doc.internal.pageSize.getHeight();
  const margin=36, printable=width-margin*2;
  let pageIndex=0;
  function startPage(title, subtitle, heading, continuation=false) {
    if(pageIndex++) doc.addPage('letter',landscape?'landscape':'portrait');
    doc.setFont('helvetica','bold');
    doc.setFontSize(22);
    doc.setTextColor(19,37,66);
    doc.text(toPdfText(title),margin,margin+18);
    doc.setFont('helvetica','normal');
    doc.setFontSize(11);
    const sub=lines(doc,subtitle,printable);
    doc.text(sub,margin,margin+38);
    const headingY=margin+48+sub.length*13;
    doc.setFont('helvetica','bold');
    doc.setFontSize(15);
    if(heading) doc.text(toPdfText(heading)+(continuation?' (continued)':''),margin,headingY);
    return headingY+(heading?14:0);
  }
  for(const sheet of section.children) {
    const title=sheet.querySelector('h1').textContent;
    const subtitle=sheet.querySelector(landscape?'p':'h2')?.textContent || '';
    const heading=landscape?sheet.querySelector('h2')?.textContent:'';
    const legend=landscape?sheet.querySelector('p:last-child')?.textContent:'';
    let y=startPage(title,subtitle,heading);
    for(const table of sheet.querySelectorAll('table')) {
      const header=[...table.querySelectorAll('th')].map(cell=>cell.textContent);
      const ratios=landscape?[.08,.09,.15,.18,.17,.33]:header.map(()=>1/header.length);
      const widths=ratios.map(r=>r*printable);
      function cells(row, isHeader) {
        doc.setFont('helvetica',isHeader?'bold':'normal');
        doc.setFontSize(10);
        return row.map((value,i)=>lines(doc,value,widths[i]-12));
      }
      function draw(row,isHeader) {
        const wrapped=cells(row,isHeader);
        const rowHeight=Math.max(22,...wrapped.map(x=>x.length*12+10));
        let x=margin;
        doc.setDrawColor(183,194,207);
        doc.setTextColor(22,34,53);
        wrapped.forEach((cell,i)=>{
          if(isHeader) doc.setFillColor(232,240,251);
          doc.rect(x,y,widths[i],rowHeight,isHeader?'FD':'S');
          doc.text(cell,x+6,y+14);
          x+=widths[i];
        });
        y+=rowHeight;
      }
      if(y+44>height-70) y=startPage(title,subtitle,heading,true);
      draw(header,true);
      for(const tr of table.querySelectorAll('tbody tr')) {
        const row=[...tr.cells].map(cell=>cell.textContent);
        const required=Math.max(22,...cells(row,false).map(x=>x.length*12+10));
        if(y+required>height-70) {y=startPage(title,subtitle,heading,true);draw(header,true);}
        draw(row,false);
      }
      y+=15;
    }
    if(legend) {
      doc.setFont('helvetica','normal');
      doc.setFontSize(10);
      doc.text(lines(doc,legend,printable),margin,y+2);
    }
  }
  for(let index=1;index<=pageIndex;index++) {
    doc.setPage(index);
    doc.setFont('helvetica','normal');
    doc.setFontSize(9);
    doc.setTextColor(70,87,110);
    doc.text(`${index} of ${pageIndex}`,width-margin,height-27,{align:'right'});
  }
  doc.save(filename);
}
