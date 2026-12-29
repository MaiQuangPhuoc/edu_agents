from datetime import datetime, timezone
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .auth import connect


router = APIRouter(prefix="/api/community", tags=["community"])


class RatingInput(BaseModel):
    stars: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=500)


def mask_email(email):
    local, separator, domain = email.partition("@")
    if not separator:
        return "••••••"
    visible = max(1, round(len(local) * 0.4))
    return f"{local[:visible]}{'*' * (len(local) - visible)}@{domain}"


def public_user(row):
    return {
        "name": row["name"],
        "email": mask_email(row["email"]),
        "picture": row["picture"],
        "class_level": row["class_level"],
        "last_seen": row["last_seen"],
    }


@router.get("")
def community(request: Request):
    user_id = request.session.get("user_id")
    with connect() as connection:
        total_users = connection.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        average = connection.execute("SELECT AVG(stars) FROM ratings").fetchone()[0]
        total_ratings = connection.execute("SELECT COUNT(*) FROM ratings").fetchone()[0]
        recent = connection.execute("""
            SELECT email,name,picture,class_level,last_seen FROM users
            ORDER BY last_seen DESC LIMIT 20
        """).fetchall()
        reviews = connection.execute("""
            SELECT u.name,u.email,u.picture,u.class_level,r.stars,r.comment,r.updated_at
            FROM ratings r JOIN users u ON u.google_sub=r.google_sub
            ORDER BY r.updated_at DESC LIMIT 20
        """).fetchall()
        mine = connection.execute("""
            SELECT stars,comment FROM ratings WHERE google_sub=?
        """, (user_id,)).fetchone() if user_id else None
    return {
        "total_users": total_users,
        "total_ratings": total_ratings,
        "average_rating": round(float(average or 0), 1),
        "recent_users": [public_user(row) for row in recent],
        "reviews": [{
            "name": row["name"],
            "email": mask_email(row["email"]),
            "picture": row["picture"],
            "class_level": row["class_level"],
            "stars": row["stars"],
            "comment": row["comment"],
            "updated_at": row["updated_at"],
        } for row in reviews],
        "my_rating": dict(mine) if mine else None,
    }


@router.post("/rating")
def save_rating(body: RatingInput, request: Request):
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(401, "Hãy đăng nhập bằng Google.")
    now = datetime.now(timezone.utc).isoformat()
    comment = body.comment.strip()
    with connect() as connection:
        connection.execute("""
            INSERT INTO ratings(google_sub,stars,comment,updated_at)
            VALUES(?,?,?,?)
            ON CONFLICT(google_sub) DO UPDATE SET
                stars=excluded.stars,comment=excluded.comment,updated_at=excluded.updated_at
        """, (user_id, body.stars, comment, now))
    return {"saved": True, "stars": body.stars, "comment": comment}
