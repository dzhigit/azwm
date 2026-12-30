-- AltynGroup Lua Contract v0.1
-- Demonstration contract: turns an incoming payment into a prepared payout.
-- ZeroChain supplies the incoming transaction; AZVM executes this rule and
-- returns the outputs plus the ALTYN:CONTRACT metadata marker.

function execute(input)
    if type(input) ~= "table" or type(input.delivery) ~= "table" then
        return { valid = false, error = "delivery_required" }
    end

    local amount = input.delivery.amount_units
    if type(amount) ~= "number" or amount <= 15 then
        return { valid = false, error = "amount_too_small" }
    end

    return {
        operation = "PAYOUT",
        outputs = {
            { address = "Zrecipient", amount_units = amount - 15 }
        }
    }
end
