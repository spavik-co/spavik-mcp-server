"""Serveur MCP de l'API Spavik.

Treize outils, ceux du perimetre moteur. Rien qui touche a la facturation ou a
l'administration, ni suppression de compte. Archiver un modele est reversible ;
le supprimer (delete_model) ne l'est pas, et ne se fait qu'a la demande de
l'utilisateur.
"""

__version__ = "0.6.0"
