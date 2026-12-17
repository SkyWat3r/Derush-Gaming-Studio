function dgsRun() {
    var file=File.openDialog("Choisir APPLIQUER_COULEURS.jsx", "*.jsx", false);
    if(!file)return "Annule";
    try {$.evalFile(file);return "Script termine : verifier la sequence creee.";}
    catch(e){return "Erreur : "+e.toString();}
}
