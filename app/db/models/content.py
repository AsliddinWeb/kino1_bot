from datetime import datetime

from sqlalchemy import (
    BigInteger, Boolean, CheckConstraint, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint, func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Movie(Base):
    __tablename__ = "movies"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[int] = mapped_column(Integer, unique=True, index=True)  # foydalanuvchi yozadigan kod
    type: Mapped[str] = mapped_column(String(8), default="movie")  # movie | series
    title_uz: Mapped[str] = mapped_column(String(256), default="")
    title_ru: Mapped[str | None] = mapped_column(String(256))
    desc_uz: Mapped[str | None] = mapped_column(Text)
    desc_ru: Mapped[str | None] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(Integer)
    genres: Mapped[str | None] = mapped_column(String(256))
    duration: Mapped[str | None] = mapped_column(String(32))
    poster_file_id: Mapped[str | None] = mapped_column(String(256))
    views: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    vip_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    seasons: Mapped[list["Season"]] = relationship(back_populates="movie", cascade="all, delete-orphan")
    files: Mapped[list["VideoFile"]] = relationship(
        back_populates="movie", cascade="all, delete-orphan", foreign_keys="VideoFile.movie_id"
    )


class Season(Base):
    __tablename__ = "seasons"
    __table_args__ = (UniqueConstraint("movie_id", "number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int] = mapped_column(Integer, ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)

    movie: Mapped[Movie] = relationship(back_populates="seasons")
    episodes: Mapped[list["Episode"]] = relationship(back_populates="season", cascade="all, delete-orphan")


class Episode(Base):
    __tablename__ = "episodes"
    __table_args__ = (UniqueConstraint("season_id", "number"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    season_id: Mapped[int] = mapped_column(Integer, ForeignKey("seasons.id", ondelete="CASCADE"), index=True)
    number: Mapped[int] = mapped_column(Integer)
    title: Mapped[str | None] = mapped_column(String(256))
    vip_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")

    season: Mapped[Season] = relationship(back_populates="episodes")
    files: Mapped[list["VideoFile"]] = relationship(
        back_populates="episode", cascade="all, delete-orphan", foreign_keys="VideoFile.episode_id"
    )


class VideoFile(Base):
    """Kino yoki qism videosi: har til va sifat uchun alohida yozuv. Video storage kanalda turadi."""

    __tablename__ = "video_files"
    __table_args__ = (
        CheckConstraint("(movie_id IS NOT NULL) <> (episode_id IS NOT NULL)", name="movie_xor_episode"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    movie_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("movies.id", ondelete="CASCADE"), index=True)
    episode_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("episodes.id", ondelete="CASCADE"), index=True)
    lang: Mapped[str] = mapped_column(String(2), default="uz")  # uz | ru
    quality: Mapped[int] = mapped_column(Integer, default=0, server_default="0")  # 480, 720, ...; 0 = belgilanmagan
    storage_chat_id: Mapped[int] = mapped_column(BigInteger)
    message_id: Mapped[int] = mapped_column(Integer)
    file_unique_id: Mapped[str | None] = mapped_column(String(128), index=True)

    movie: Mapped[Movie | None] = relationship(back_populates="files", foreign_keys=[movie_id])
    episode: Mapped[Episode | None] = relationship(back_populates="files", foreign_keys=[episode_id])


class ViewLog(Base):
    __tablename__ = "view_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(BigInteger, index=True)
    movie_id: Mapped[int] = mapped_column(Integer, index=True)
    episode_id: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), index=True)
