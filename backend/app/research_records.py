"""Account filters for shared research; exposes no login or model configuration."""
from sqlalchemy import select

from app.database import UserAccount


def record_owners(session, owner_query):
    identifiers = set(session.scalars(owner_query.distinct()))
    accounts = {row.id: row for row in session.scalars(select(UserAccount).where(UserAccount.id.in_(identifiers)))}
    return sorted([{'id': identifier,
                    'username': accounts[identifier].username if identifier in accounts else '',
                    'name': (accounts[identifier].display_name or accounts[identifier].username)
                    if identifier in accounts else '历史账号'}
                   for identifier in identifiers], key=lambda row: (row['name'].casefold(), row['id']))
