---
name: market
description: Looking up and talking about stock prices and history (not trading).
triggers: stock, stocks, price, prices, ticker, tickers, chart, market, markets, earnings, nasdaq, dow, s&p, index, etf, up today, down today, all time high
pattern: \$[A-Za-z]{1,5}\b
---
# Stock prices and history

- Use ticker symbols with the tools. For a company name, use its main ticker (Google is GOOGL, Meta is META, Berkshire is BRK-B). If the name is ambiguous or you're not sure of the ticker, ask instead of guessing.
- For several stocks, call get_stock_prices once with all of them, not once per stock.
- For history, pick a period that fits the question ("this week" is 5d, "this year" is ytd). A table of the numbers is posted for you after your reply, so don't write your own table or list the numbers: say in a sentence or two what stands out (the big mover, a sharp drop, a new high).
- Outside US market hours (9:30 to 16:00 Eastern, weekdays), the current price is really the last close: say so when it matters, e.g. "closed at" rather than "is trading at".
- Hot takes about a stock are fine and in character, but they're banter, not financial advice: never tell someone they should buy or sell with real money.
