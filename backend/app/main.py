"""FastAPI app: score a screening, store it in SQLite, list and delete past ones.

Metrics (/metrics), JSON request logs and traces come from app.observability."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from opentelemetry.sdk.trace.export import SpanExporter

from app import observability
from app.database import Screening, make_sessionmaker
from app.fhir import screening_to_bundle
from app.predictor import Predictor
from app.schemas import Health, ScreeningInput, ScreeningResult

BACKEND_DIR = Path(__file__).resolve().parent.parent
DEFAULT_MODEL = BACKEND_DIR / "ml" / "artifacts" / "model.joblib"


def to_result(row: Screening) -> ScreeningResult:
    return ScreeningResult(
        id=row.id,
        created_at=row.created_at,
        answers=row.answers,
        score=row.score,
        band=row.band,
        flagged=row.score >= 0.5,
        top_factors=row.top_factors,
    )


def create_app(
    model_path: Path | None = None,
    database_url: str | None = None,
    span_exporter: SpanExporter | None = None,
) -> FastAPI:
    model_path = Path(model_path or os.getenv("MODEL_PATH", DEFAULT_MODEL))
    database_url = database_url or os.getenv("DATABASE_URL", "sqlite:///./screenings.db")

    app = FastAPI(title="Heart Disease Risk Screener", version="1.0.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:5173").split(","),
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Content-Type", observability.REQUEST_ID_HEADER],
        expose_headers=[observability.REQUEST_ID_HEADER],
    )
    observability.install(app, span_exporter)

    # A missing model shouldn't stop the API from starting; /api/health reports it.
    app.state.predictor = Predictor(model_path) if model_path.exists() else None
    _, SessionLocal = make_sessionmaker(database_url)

    def get_db() -> Iterator[Session]:
        with SessionLocal() as session:
            yield session

    def get_predictor(request: Request) -> Predictor:
        predictor = request.app.state.predictor
        if predictor is None:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE,
                "Model not trained yet. Run `python -m ml.fetch_data && python -m ml.train`.",
            )
        return predictor

    @app.get("/api/health", response_model=Health)
    def health(request: Request) -> Health:
        predictor = request.app.state.predictor
        return Health(
            status="ok",
            model_loaded=predictor is not None,
            metrics=predictor.metrics if predictor else None,
        )

    @app.post("/api/screenings", response_model=ScreeningResult, status_code=status.HTTP_201_CREATED)
    def create_screening(
        body: ScreeningInput,
        db: Session = Depends(get_db),
        predictor: Predictor = Depends(get_predictor),
    ) -> ScreeningResult:
        with observability.child_span(app, "model.predict") as span:
            prediction = predictor.predict(body.to_features())
            span.set_attribute("risk.band", prediction.band)
        row = Screening(
            answers=body.model_dump(),
            score=prediction.score,
            band=prediction.band,
            top_factors=prediction.top_factors,
        )
        db.add(row)
        db.commit()
        app.state.metrics.screenings.labels(prediction.band).inc()
        observability.logger.info("screening scored", extra={"band": prediction.band})
        return to_result(row)

    @app.get("/api/screenings", response_model=list[ScreeningResult])
    def list_screenings(
        limit: int = Query(20, ge=1, le=100), db: Session = Depends(get_db)
    ) -> list[ScreeningResult]:
        rows = db.scalars(
            select(Screening).order_by(Screening.created_at.desc(), Screening.id.desc()).limit(limit)
        )
        return [to_result(r) for r in rows]

    @app.get("/api/screenings/{screening_id}/fhir")
    def screening_as_fhir(screening_id: int, db: Session = Depends(get_db)) -> JSONResponse:
        row = db.get(Screening, screening_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Screening not found")
        bundle = screening_to_bundle(row.id, row.created_at, row.answers, row.score, row.band)
        return JSONResponse(bundle, media_type="application/fhir+json")

    @app.delete("/api/screenings/{screening_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_screening(screening_id: int, db: Session = Depends(get_db)) -> None:
        row = db.get(Screening, screening_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Screening not found")
        db.delete(row)
        db.commit()

    return app
