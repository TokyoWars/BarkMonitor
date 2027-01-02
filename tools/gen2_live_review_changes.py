"""Route the two review purposes to verified AI-flagged excerpts."""
CHANGES = (
    (b'"focus37": "Development only. Review difficult five-second sounds and detector disagreements. Labels may train the candidate; independent reviews remain protected."',
     b'"focus37": "Review AI-flagged excerpts. Answers are saved as suggestions for development; training integration is pending."'),
    (b'"other49": "Development only. Review four-second excerpts to help distinguish the target dog from other dogs."',
     b'"other49": "Review AI-flagged excerpts. Choose Other dog when you recognize a different dog. Answers are saved as suggestions."'),
    (b"const historical61=['quick','recheck37','focus37','other49','historical','active_historical'];",
     b"const historical61=['quick','recheck37','historical','active_historical'];"),
    (b"if(mode==='blind41'||mode==='suggested')return new Date(now.getFullYear(),now.getMonth(),now.getDate());",
     b"if(['blind41','focus37','other49','suggested'].includes(mode))return new Date(now.getFullYear(),now.getMonth(),now.getDate());"),
    (b"mode=${encodeURIComponent(requestedMode61)}",
     b"mode=${encodeURIComponent(!reviewed&&['focus37','other49'].includes(requestedMode61)?'suggested':requestedMode61)}"),
    (b"const historical=['quick','recheck37','focus37','other49','historical','active_historical'].includes",
     b"const historical=['quick','recheck37','historical','active_historical'].includes"),
    ("for(const [k,v] of [['yes','Yes — target dog']".encode(),
     "const other=node('button','Other dog');other.type='button';other.onclick=()=>{reason.value='other_dog';submit('no')};controls.push(other);box.append(other);\nfor(const [k,v] of [['yes','Yes — target dog']".encode()),
)
