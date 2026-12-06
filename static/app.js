// Mode jour / mode nuit, mémorisé sur l'appareil
(function () {
  var cle = 'superviz-theme';
  var bouton = document.getElementById('theme');
  function appliquer(t) {
    document.documentElement.setAttribute('data-theme', t);
    if (bouton) bouton.setAttribute('aria-label', t === 'dark' ? 'Passer en mode jour' : 'Passer en mode nuit');
  }
  try { appliquer(localStorage.getItem(cle) || 'light'); } catch (e) { appliquer('light'); }
  if (bouton) bouton.addEventListener('click', function () {
    var t = document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark';
    appliquer(t);
    try { localStorage.setItem(cle, t); } catch (e) {}
  });

  // Changer d'agence dès qu'on choisit dans la liste
  var choix = document.getElementById('choix-agence');
  if (choix) choix.addEventListener('change', function () { choix.form.submit(); });

  // Demander confirmation avant de supprimer
  document.querySelectorAll('form[data-confirmer]').forEach(function (f) {
    f.addEventListener('submit', function (e) {
      if (!window.confirm(f.getAttribute('data-confirmer'))) e.preventDefault();
    });
  });

  // Marquer « Envoyé » quand on ouvre WhatsApp pour un destinataire
  document.querySelectorAll('a[data-envoi]').forEach(function (a) {
    a.addEventListener('click', function () {
      a.textContent = '✓ Ouvert dans WhatsApp';
      a.classList.add('clair');
    });
  });
})();
