from typing import TYPE_CHECKING, Any, ClassVar, NamedTuple, Self

if TYPE_CHECKING:
    from pfund_blocks.adapters.adapter_base import BaseAdapter

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from pfund_blocks.entities.markets.market_base import BaseMarket
from pfund_blocks.entities.products.product_basis import ProductBasis
from pfund_blocks.entities.products.product_type import ProductType


class ProductKey(NamedTuple):
    """Unique key of a product within a source, the venue's symbol plus the product type,
    e.g. Bybit's BTCUSDT is both a spot pair and a perpetual."""

    symbol: str
    product_type: ProductType

    def __str__(self) -> str:
        # e.g. BTCUSDT.CRYPTO, BTCUSDT.PERPETUAL
        return f"{self.symbol}.{self.product_type}"


class BaseProduct(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str = Field(
        description="""
            where the product comes from, either a trading venue (e.g. BYBIT, HYPERLIQUID) or a data source (e.g. YAHOO_FINANCE).
            Whether the source is a trading venue is up to the consumer to decide, e.g. pfund checks it against its TradingVenue enum.
        """,
    )
    exchange: str | None = None
    basis: ProductBasis
    symbol: str = Field(
        default="",
        description="""
            product symbol used by the trading venue.
            If not provided, it will be derived automatically based on conventions e.g. AAPL_USD_STK -> AAPL.
            Note that the derived symbol might not be correct, it would be better to provide it manually when it is wrong.
        """,
    )
    name: str = Field(
        default="",
        description="unique product name, if not provided, source + symbol will be used",
    )
    market: BaseMarket | None = Field(
        default=None,
        description="""
            the trading venue's market of this product, e.g. tick_size/lot_size.
            None for a data source, or when the market is not loaded.
            Not part of the product's identity, i.e. ignored by == and hash().
        """,
    )

    @field_validator("source", "exchange", mode="before")
    @classmethod
    def _uppercase(cls, value: Any) -> Any:
        # case-insensitive, e.g. source="bybit" is BYBIT, otherwise the same product would not be equal
        if isinstance(value, str):
            return value.upper()
        return value

    @model_validator(mode="after")
    def _derive_symbol_and_name(self, info: ValidationInfo) -> Self:
        """Derives the symbol and name if not provided, with the source's conventions if an adapter is in the context.

        e.g. Product.model_validate({...}, context={"adapter": adapter}), the adapter is not stored in the product.
        """
        adapter: BaseAdapter | None = (info.context or {}).get("adapter")
        # NOTE: object.__setattr__ is needed since the model is frozen,
        # it is safe here because the product is still being constructed
        if not self.symbol:
            symbol = adapter.create_symbol(self) if adapter else self._create_symbol()
            object.__setattr__(self, "symbol", symbol)
        # after the symbol, since the name is usually derived from it
        if not self.name:
            name = adapter.create_name(self) if adapter else self._create_name()
            object.__setattr__(self, "name", name)
        return self

    # Override this method to customize the symbol creation logic
    def _create_symbol(self) -> str:
        raise ValueError(
            f"symbol is required for {self.basis}, pass symbol=... or override _create_symbol()"
        )

    # Override this method to customize the name creation logic
    def _create_name(self) -> str:
        return f"{self.source}_{self.symbol}"

    @property
    def base_asset(self) -> str:
        return self.basis.base_asset

    base = base_asset

    @property
    def quote_asset(self) -> str:
        return self.basis.quote_asset

    quote = quote_asset

    @property
    def settlement_currency(self) -> str:
        """Use the venue's settlement currency when available, otherwise infer it from the contract."""
        if self.market and self.market.settlement_currency:
            return self.market.settlement_currency
        return self.base_asset if self.is_inverse() else self.quote_asset

    @property
    def asset_pair(self) -> str:
        return self.basis.asset_pair

    @property
    def product_type(self) -> ProductType:
        return self.basis.product_type

    type = product_type

    @property
    def key(self) -> ProductKey:
        return ProductKey(symbol=self.symbol, product_type=self.product_type)

    @classmethod
    def get_allowed_specs(cls) -> set[str]:
        """Gets all spec field names (required + optional), i.e. the fields a product class adds on top of BaseProduct."""
        return set(cls.model_fields) - set(BaseProduct.model_fields)

    @classmethod
    def get_required_specs(cls) -> set[str]:
        """Gets spec fields that must be provided (no default)."""
        return {
            field_name
            for field_name in cls.get_allowed_specs()
            if cls.model_fields[field_name].is_required()
        }

    @property
    def specs(self) -> dict[str, Any]:
        """The fields a product class adds on top of BaseProduct, e.g. for options, strike_price, expiration etc.

        Most of them make a product unique, except the ones in _NON_IDENTITY_FIELDS, e.g. multiplier.
        """
        return {
            field_name: getattr(self, field_name)
            for field_name in sorted(self.get_allowed_specs())
        }

    # excluded from equality and hashing, they describe the product but do not identify it:
    # - market: the same product with or without its market (or before/after e.g. a tick size change)
    # - multiplier: the same contract whether or not its multiplier is known (default 1)
    _NON_IDENTITY_FIELDS: ClassVar[frozenset[str]] = frozenset({"market", "multiplier"})

    def _identity(self) -> tuple[Any, ...]:
        return (
            type(self),
            *(
                value
                for field, value in self.__dict__.items()
                if field not in self._NON_IDENTITY_FIELDS
            ),
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, BaseProduct):
            return NotImplemented
        return self._identity() == other._identity()

    def __hash__(self) -> int:
        return hash(self._identity())

    def __str__(self) -> str:
        # e.g. BYBIT BTC_USDT_PERPETUAL (symbol=BTCUSDT, name=BYBIT_BTCUSDT)
        # NOTE: __repr__ is pydantic's default, which shows all fields including specs
        return f"{self.source} {self.basis} (symbol={self.symbol}, name={self.name})"

    def to_dict(self) -> dict[str, Any]:
        return self.model_dump()

    def to_json(self) -> str:
        return self.model_dump_json()

    # shortcuts to the product type, e.g. product.is_perpetual() instead of product.type.is_perpetual()
    # asset type
    def is_etf(self) -> bool:
        return self.product_type.is_etf()

    def is_mutual_fund(self) -> bool:
        return self.product_type.is_mutual_fund()

    def is_future(self) -> bool:
        return self.product_type.is_future()

    def is_option(self) -> bool:
        return self.product_type.is_option()

    def is_index(self) -> bool:
        return self.product_type.is_index()

    def is_outcome(self) -> bool:
        return self.product_type.is_outcome()

    # modifiers
    def is_inverse(self) -> bool:
        return self.product_type.is_inverse()

    def is_perpetual(self) -> bool:
        return self.product_type.is_perpetual()

    is_perp = is_perpetual

    def is_leveraged(self) -> bool:
        return self.product_type.is_leveraged()

    def is_short(self) -> bool:
        return self.product_type.is_short()

    # spot + asset class, same as the aliases STOCK, BOND etc., e.g. is_crypto_spot() is False for a crypto perpetual
    # NOTE: these are shortcuts for simple cases, for exposure instead, e.g. any crypto product, check product_type.asset_class directly
    def is_stock(self) -> bool:
        return self.product_type.is_stock()

    def is_bond(self) -> bool:
        return self.product_type.is_bond()

    def is_forex(self) -> bool:
        return self.product_type.is_forex()

    is_fx = is_forex

    def is_crypto_spot(self) -> bool:
        return self.product_type.is_crypto_spot()

    def is_commodity_spot(self) -> bool:
        return self.product_type.is_commodity_spot()
